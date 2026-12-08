from __future__ import annotations

import errno
import time
from typing import TYPE_CHECKING, Any
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape

from middlewared.api.current import Route53SchemaArgs
from middlewared.service import CallError
from middlewared.utils.aws import AWSError, aws_request

from .base import Authenticator

if TYPE_CHECKING:
    from middlewared.main import Middleware

ROUTE53_URL = 'https://route53.amazonaws.com/2013-04-01'
NS = '{https://route53.amazonaws.com/doc/2013-04-01/}'


class Route53Authenticator(Authenticator):

    NAME = 'route53'
    SCHEMA_MODEL = Route53SchemaArgs

    def initialize_credentials(self) -> None:
        self.access_key_id: str = self.attributes['access_key_id']
        self.secret_access_key: str = self.attributes['secret_access_key']

    @staticmethod
    async def validate_credentials(middleware: Middleware, data: dict[str, Any]) -> dict[str, Any]:
        return data

    def route53_request(self, method: str, path: str, body: str = '') -> ET.Element:
        # Route53 is a global service. AWS wants its requests signed for us-east-1.
        r = aws_request(
            method,
            f'{ROUTE53_URL}{path}',
            region='us-east-1',
            service='route53',
            access_key=self.access_key_id,
            secret_key=self.secret_access_key,
            body=body.encode(),
            headers={'Content-Type': 'application/xml'} if body else None,
        )
        return ET.fromstring(r.content)

    def _perform(self, domain: str, validation_name: str, validation_content: str) -> Any:
        return self._change_txt_record('UPSERT', validation_name, validation_content)

    def wait_for_records_to_propagate(self, resp_change_info: Any) -> None:
        """
        Wait for a change to be propagated to all Route53 DNS servers.
        https://docs.aws.amazon.com/Route53/latest/APIReference/API_GetChange.html
        """
        # The change ID comes back as "/change/<id>".
        change_id = resp_change_info.rsplit('/', 1)[-1]
        status = None
        for unused_n in range(0, 120):
            status = self.route53_request('GET', f'/change/{change_id}').findtext(f'{NS}ChangeInfo/{NS}Status')
            if status == 'INSYNC':
                return
            time.sleep(5)

        raise CallError(f'Timed out waiting for Route53 change. Current status: {status}')

    def _find_zone_id_for_domain(self, domain: str) -> Any:
        # Finding zone id for the given domain
        target_labels = domain.rstrip('.').split('.')
        zones: list[tuple[str, str]] = []
        marker = None
        try:
            while True:
                page = self.route53_request('GET', '/hostedzone' + (f'?marker={marker}' if marker else ''))
                for zone in page.iter(f'{NS}HostedZone'):
                    if zone.findtext(f'{NS}Config/{NS}PrivateZone') == 'true':
                        continue

                    name = zone.findtext(f'{NS}Name', '')
                    candidate_labels = name.rstrip('.').split('.')
                    if candidate_labels == target_labels[-len(candidate_labels):]:
                        zones.append((name, zone.findtext(f'{NS}Id', '')))

                if page.findtext(f'{NS}IsTruncated') != 'true':
                    break
                marker = page.findtext(f'{NS}NextMarker')
            if not zones:
                raise CallError(f'Unable to find a Route53 hosted zone for {domain}', errno=errno.ENOENT)
        except AWSError as e:
            raise CallError(f'Failed to get Hosted zones with provided credentials :{e}')

        # Order the zones that are suffixes for our desired to domain by
        # length, this puts them in an order like:
        # ["foo.bar.baz.com", "bar.baz.com", "baz.com", "com"]
        # And then we choose the first one, which will be the most specific.
        zones.sort(key=lambda z: len(z[0]), reverse=True)
        # The zone ID comes back as "/hostedzone/<id>".
        return zones[0][1].rsplit('/', 1)[-1]

    def _change_txt_record(self, action: str, validation_domain_name: str, validation: str) -> Any:
        if action not in ('UPSERT', 'DELETE'):
            raise CallError('Please specify a valid action for changing TXT record for Route53')

        zone_id = self._find_zone_id_for_domain(validation_domain_name)
        body = f'''<?xml version="1.0" encoding="UTF-8"?>
<ChangeResourceRecordSetsRequest xmlns="{NS.strip('{}')}">
  <ChangeBatch>
    <Comment>TrueNAS-dns-route53 certificate validation {action}</Comment>
    <Changes>
      <Change>
        <Action>{action}</Action>
        <ResourceRecordSet>
          <Name>{escape(validation_domain_name)}</Name>
          <Type>TXT</Type>
          <TTL>10</TTL>
          <ResourceRecords>
            <ResourceRecord><Value>"{escape(validation)}"</Value></ResourceRecord>
          </ResourceRecords>
        </ResourceRecordSet>
      </Change>
    </Changes>
  </ChangeBatch>
</ChangeResourceRecordSetsRequest>'''
        try:
            response = self.route53_request('POST', f'/hostedzone/{zone_id}/rrset/', body)
            return response.findtext(f'{NS}ChangeInfo/{NS}Id')
        except Exception as e:
            raise CallError(f'Failed to {action} Route53 record sets: {e}')

    def _cleanup(self, domain: str, validation_name: str, validation_content: str) -> None:
        self._change_txt_record('DELETE', validation_name, validation_content)
