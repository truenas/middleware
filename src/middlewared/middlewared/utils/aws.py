import datetime
import hashlib
import hmac
from urllib.parse import parse_qsl, quote, urlsplit
import xml.etree.ElementTree as ET

import requests

from middlewared.service_exception import CallError
from middlewared.utils.network import INTERNET_TIMEOUT


class AWSError(CallError):
    """An error response from AWS or from an S3-compatible server."""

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


def check_response(r: requests.Response) -> None:
    """Raise `AWSError` with the code and the message from the XML body when the request failed."""
    if r.status_code < 300:
        return

    code, message = str(r.status_code), r.reason
    try:
        root = ET.fromstring(r.content)
    except ET.ParseError:
        raise AWSError(code, message) from None

    for element in root.iter():
        name = element.tag.rpartition("}")[2]
        if name == "Code" and element.text:
            code = element.text
        elif name == "Message" and element.text:
            message = element.text
    raise AWSError(code, message)


def aws_request(
    method: str,
    url: str,
    *,
    region: str,
    service: str,
    access_key: str,
    secret_key: str,
    body: bytes = b"",
    headers: dict[str, str] | None = None,
) -> requests.Response:
    """Sign a request with `sign_v4`, send it, and raise `AWSError` when it fails."""
    headers = {**(headers or {}), **sign_v4(method, url, body, region, service, access_key, secret_key)}
    # A redirect would go to a host that the signature is not for, so treat it as a failure.
    r = requests.request(method, url, data=body, headers=headers, timeout=INTERNET_TIMEOUT, allow_redirects=False)
    check_response(r)
    return r
