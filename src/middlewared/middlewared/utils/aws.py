import base64
import datetime
from email.utils import formatdate
import hashlib
import hmac
import re
from typing import Any, Literal
from urllib.parse import parse_qsl, quote, urlencode, urlsplit
import xml.etree.ElementTree as ET

import requests

from middlewared.service_exception import CallError
from middlewared.utils.network import INTERNET_TIMEOUT

ROUTE53_NS = "https://route53.amazonaws.com/doc/2013-04-01/"


class AWSError(CallError):
    """An error response from AWS or from an S3-compatible server, or a parameter that botocore would refuse."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"{code}: {message}")


def canonical_query(query: str) -> str:
    # AWS sorts the parameters and encodes them again. A key without a value, such as `?location`, gets an `=`.
    pairs = sorted(
        (quote(key, safe=""), quote(value, safe="")) for key, value in parse_qsl(query, keep_blank_values=True)
    )
    return "&".join(f"{key}={value}" for key, value in pairs)


def sign_v4(
    method: str,
    url: str,
    body: bytes,
    region: str,
    service: str,
    access_key: str,
    secret_key: str,
    now: datetime.datetime | None = None,
) -> dict[str, str]:
    """
    Return the headers that sign a request with AWS Signature Version 4.

    This follows the AWS example that signs a request without an SDK.
    https://github.com/aws-samples/sigv4-signing-examples/blob/main/no-sdk/python/main.py

    `url` must already be URI-encoded, because the path goes into the signature as it is. S3 needs this.
    Other AWS services encode the path one more time, which gives the same result for the plain paths that
    middleware sends.
    """
    parts = urlsplit(url)
    amz_date = (now or datetime.datetime.now(datetime.UTC)).strftime("%Y%m%dT%H%M%SZ")
    date_stamp = amz_date[:8]
    payload_hash = hashlib.sha256(body).hexdigest()

    headers = {"host": parts.netloc, "x-amz-date": amz_date}
    if service == "s3":
        # S3 also needs the payload hash in a header.
        headers["x-amz-content-sha256"] = payload_hash
    signed_headers = ";".join(sorted(headers))
    canonical_headers = "".join(f"{name}:{headers[name]}\n" for name in sorted(headers))
    canonical_request = "\n".join(
        [method, parts.path or "/", canonical_query(parts.query), canonical_headers, signed_headers, payload_hash]
    )

    credential_scope = f"{date_stamp}/{region}/{service}/aws4_request"
    string_to_sign = "\n".join(
        ["AWS4-HMAC-SHA256", amz_date, credential_scope, hashlib.sha256(canonical_request.encode()).hexdigest()]
    )
    key = f"AWS4{secret_key}".encode()
    for scope_part in (date_stamp, region, service, "aws4_request"):
        key = hmac.new(key, scope_part.encode(), hashlib.sha256).digest()
    signature = hmac.new(key, string_to_sign.encode(), hashlib.sha256).hexdigest()

    headers["authorization"] = (
        f"AWS4-HMAC-SHA256 Credential={access_key}/{credential_scope}, "
        f"SignedHeaders={signed_headers}, Signature={signature}"
    )
    return headers


def sign_v2(method: str, url: str, access_key: str, secret_key: str, date: str | None = None) -> dict[str, str]:
    """
    Return the headers that sign a request with AWS Signature Version 2, which old S3-compatible servers need.

    The URL must be path-style. The signature includes no Content-MD5, Content-Type or x-amz-* header, and it
    includes all of the query string. This is correct for the only request that middleware signs this way,
    GET ?location.
    """
    parts = urlsplit(url)
    date = date or formatdate(usegmt=True)
    resource = parts.path + (f"?{parts.query}" if parts.query else "")
    string_to_sign = f"{method}\n\n\n{date}\n{resource}"
    signature = base64.b64encode(hmac.new(secret_key.encode(), string_to_sign.encode(), hashlib.sha1).digest())
    return {"Date": date, "Authorization": f"AWS {access_key}:{signature.decode()}"}


def check_bucket_name(name: str) -> str:
    # This is the check that botocore makes. The name goes into the URL path, so it must not contain characters
    # such as "/" or "?".
    if not re.fullmatch(r"[a-zA-Z0-9.\-_]{1,255}", name):
        raise AWSError("ParamValidationError", f"Invalid bucket name {name!r}")
    return name


def dict_to_xml(parent: ET.Element, data: dict[str, Any]) -> None:
    # Route53 puts each list item in an element named after the list without its last "s", for example
    # <Changes><Change>. This is true for every list in a ChangeBatch.
    for key, value in data.items():
        element = ET.SubElement(parent, key)
        if isinstance(value, dict):
            dict_to_xml(element, value)
        elif isinstance(value, list):
            for item in value:
                dict_to_xml(ET.SubElement(element, key.removesuffix("s")), item)
        else:
            element.text = str(value)


def route53_change_info(r: requests.Response) -> dict[str, Any]:
    root = ET.fromstring(r.content)
    return {"Id": root.findtext("{*}ChangeInfo/{*}Id"), "Status": root.findtext("{*}ChangeInfo/{*}Status")}


class AWSClient:
    """
    A small client for the AWS operations that middleware uses.

    The constructor and the methods have the names and the arguments of boto3. The methods return the parts of
    the boto3 results that middleware reads. All errors are `AWSError`.
    """

    def __init__(
        self,
        service: str,
        *,
        aws_access_key_id: str,
        aws_secret_access_key: str,
        region_name: str | None = None,
        endpoint_url: str | None = None,
        signature_version: Literal["v4", "s3"] = "v4",
        user_agent: str | None = None,
    ) -> None:
        # The region can go into the host name, so it must not change the URL. botocore makes the same check.
        if region_name is not None and not re.fullmatch(r"[a-zA-Z0-9-]+", region_name):
            raise AWSError("InvalidRegion", f"Invalid AWS region {region_name!r}")

        self.service = service
        self.region = region_name or "us-east-1"
        self.access_key = aws_access_key_id
        self.secret_key = aws_secret_access_key
        # "s3" is Signature Version 2, as in botocore.
        self.signature_version = signature_version
        self.user_agent = user_agent
        if endpoint_url:
            self.endpoint = endpoint_url.rstrip("/")
        elif service == "route53" or (service == "s3" and region_name is None):
            # These have one global endpoint.
            self.endpoint = f"https://{service}.amazonaws.com"
        else:
            # The China regions use a different domain.
            suffix = ".cn" if self.region.startswith("cn-") else ""
            self.endpoint = f"https://{service}.{self.region}.amazonaws.com{suffix}"

    def request(
        self, method: str, path: str, body: bytes = b"", headers: dict[str, str] | None = None
    ) -> requests.Response:
        """Sign a request, send it, and raise `AWSError` when it fails."""
        url = f"{self.endpoint}{path}"
        headers = dict(headers or {})
        if self.user_agent:
            headers["User-Agent"] = self.user_agent
        if self.signature_version == "s3":
            headers.update(sign_v2(method, url, self.access_key, self.secret_key))
        else:
            headers.update(sign_v4(method, url, body, self.region, self.service, self.access_key, self.secret_key))

        # A redirect would go to a host that the signature is not for, so treat it as a failure.
        r = requests.request(method, url, data=body, headers=headers, timeout=INTERNET_TIMEOUT, allow_redirects=False)
        if r.status_code < 300:
            return r

        code, message = str(r.status_code), r.reason
        try:
            root = ET.fromstring(r.content)
        except ET.ParseError:
            pass
        else:
            code = root.findtext(".//{*}Code") or code
            message = root.findtext(".//{*}Message") or message
        raise AWSError(code, message)

    def publish(self, TopicArn: str, Subject: str, Message: str) -> None:
        body = urlencode(
            {"Action": "Publish", "Version": "2010-03-31", "TopicArn": TopicArn, "Subject": Subject, "Message": Message}
        )
        self.request("POST", "/", body.encode(), {"Content-Type": "application/x-www-form-urlencoded; charset=utf-8"})

    def get_bucket_location(self, Bucket: str) -> dict[str, Any]:
        r = self.request("GET", f"/{check_bucket_name(Bucket)}?location")
        # The response is <LocationConstraint>, which is empty for us-east-1.
        return {"LocationConstraint": ET.fromstring(r.content).text}

    def create_bucket(self, Bucket: str) -> None:
        self.request("PUT", f"/{check_bucket_name(Bucket)}")

    def list_hosted_zones(self) -> dict[str, Any]:
        """Return all hosted zones. Unlike boto3, this follows NextMarker and gets every page."""
        zones: list[dict[str, Any]] = []
        marker = None
        while True:
            r = self.request("GET", "/2013-04-01/hostedzone" + (f"?marker={marker}" if marker else ""))
            root = ET.fromstring(r.content)
            for zone in root.iterfind(".//{*}HostedZone"):
                zones.append(
                    {
                        "Id": zone.findtext("{*}Id"),
                        "Name": zone.findtext("{*}Name"),
                        "Config": {"PrivateZone": zone.findtext("{*}Config/{*}PrivateZone") == "true"},
                    }
                )
            if root.findtext("{*}IsTruncated") != "true":
                return {"HostedZones": zones}
            marker = root.findtext("{*}NextMarker")

    def change_resource_record_sets(self, HostedZoneId: str, ChangeBatch: dict[str, Any]) -> dict[str, Any]:
        root = ET.Element("ChangeResourceRecordSetsRequest", xmlns=ROUTE53_NS)
        dict_to_xml(ET.SubElement(root, "ChangeBatch"), ChangeBatch)
        # Like boto3, accept the zone ID as "/hostedzone/<id>" or as "<id>".
        r = self.request(
            "POST",
            f"/2013-04-01/hostedzone/{HostedZoneId.rsplit('/', 1)[-1]}/rrset/",
            ET.tostring(root, encoding="UTF-8", xml_declaration=True),
            {"Content-Type": "application/xml"},
        )
        return {"ChangeInfo": route53_change_info(r)}

    def get_change(self, Id: str) -> dict[str, Any]:
        # Like boto3, accept the change ID as "/change/<id>" or as "<id>".
        r = self.request("GET", f"/2013-04-01/change/{Id.rsplit('/', 1)[-1]}")
        return {"ChangeInfo": route53_change_info(r)}
