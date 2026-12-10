from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

import requests

from middlewared.api.current import CloudFlareSchemaArgs
from middlewared.service_exception import ValidationErrors
from middlewared.utils.network import INTERNET_TIMEOUT

from .base import Authenticator

if TYPE_CHECKING:
    from middlewared.main import Middleware

__all__ = ('CloudFlareAuthenticator',)

logger = logging.getLogger(__name__)

CLOUDFLARE_API = 'https://api.cloudflare.com/client/v4'


class CloudflareClient:
    """Minimal Cloudflare DNS API client for ACME TXT challenge records."""

    def __init__(self, api_token: str | None, email: str | None, api_key: str | None) -> None:
        self.session = requests.Session()
        if api_token:
            self.session.headers['Authorization'] = f'Bearer {api_token}'
        else:
            self.session.headers.update({'X-Auth-Email': email or '', 'X-Auth-Key': api_key or ''})

    def request(self, method: str, path: str, **kwargs: Any) -> Any:
        response = self.session.request(method, f'{CLOUDFLARE_API}{path}', timeout=INTERNET_TIMEOUT, **kwargs)
        try:
            data = response.json()
        except ValueError:
            response.raise_for_status()
            raise

        if not data.get('success'):
            errors = ', '.join(f'{error.get("code")} {error.get("message")}' for error in data.get('errors') or [])
            raise requests.HTTPError(f'Cloudflare API error ({response.status_code}): {errors}', response=response)

        return data['result']

    def zone_id(self, domain: str) -> str:
        # Try the domain and then each parent domain until Cloudflare knows the zone
        labels = domain.split('.')
        for i in range(len(labels)):
            if zones := self.request('GET', '/zones', params={'name': '.'.join(labels[i:]), 'per_page': 1}):
                return str(zones[0]['id'])

        raise LookupError(
            f'Unable to find a Cloudflare zone for {domain!r}. Please confirm that the domain is correct '
            'and that the Cloudflare credentials have access to it.'
        )

    def add_txt_record(self, domain: str, validation_name: str, validation_content: str) -> None:
        self.request('POST', f'/zones/{self.zone_id(domain)}/dns_records', json={
            'type': 'TXT',
            'name': validation_name,
            'content': validation_content,
            'ttl': 600,
        })

    def del_txt_record(self, domain: str, validation_name: str, validation_content: str) -> None:
        zone_id = self.zone_id(domain)
        records = self.request('GET', f'/zones/{zone_id}/dns_records', params={
            'type': 'TXT',
            'name': validation_name,
            'content': validation_content,
        })
        for record in records:
            self.request('DELETE', f'/zones/{zone_id}/dns_records/{record["id"]}')


class CloudFlareAuthenticator(Authenticator):

    NAME = 'cloudflare'
    PROPAGATION_DELAY = 60
    SCHEMA_MODEL = CloudFlareSchemaArgs

    def initialize_credentials(self) -> None:
        self.cloudflare_email: str | None = self.attributes.get('cloudflare_email')
        self.api_key: str | None = self.attributes.get('api_key')
        self.api_token: str | None = self.attributes.get('api_token')

    @staticmethod
    async def validate_credentials(middleware: Middleware, data: dict[str, Any]) -> dict[str, Any]:
        verrors = ValidationErrors()
        if data.get('api_token'):
            if data.get('cloudflare_email'):
                verrors.add(
                    'cloudflare_email',
                    'The Cloudflare email should not be specified when using an "api_token."'
                    ' It is only required when using an "api_key."'
                )
            if data.get('api_key'):
                verrors.add(
                    'api_key',
                    'You can use either an "api_token" or the combination of'
                    ' "Cloudflare email + api_key" (old way) for verification, but not both.'
                )

        elif data.get('cloudflare_email') or data.get('api_key'):
            if not data.get('cloudflare_email'):
                verrors.add(
                    'cloudflare_email',
                    'Attribute is required when using a Global API Key (should be associated with Cloudflare account).'
                )
            if not data.get('api_key'):
                verrors.add('api_key', 'Attribute is required when using a Global API Key.')
        else:
            verrors.add('api_token', 'Attribute must be specified when Global API Key is not specified.')

        verrors.check()
        return data

    def _perform(self, domain: str, validation_name: str, validation_content: str) -> None:
        self.get_client().add_txt_record(domain, validation_name, validation_content)

    def get_client(self) -> CloudflareClient:
        return CloudflareClient(self.api_token, self.cloudflare_email, self.api_key)

    def _cleanup(self, domain: str, validation_name: str, validation_content: str) -> None:
        self.get_client().del_txt_record(domain, validation_name, validation_content)
