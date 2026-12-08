from __future__ import annotations

import base64
from email.utils import formatdate
import hashlib
import hmac
from typing import TYPE_CHECKING, Any
from urllib.parse import quote, urlsplit
import xml.etree.ElementTree as ET

import requests

from middlewared.api.current import S3CredentialsModel
from middlewared.plugins.cloud.rclone.base import BaseRcloneRemote
from middlewared.utils.aws import aws_request, check_response
from middlewared.utils.lang import undefined
from middlewared.utils.network import INTERNET_TIMEOUT

if TYPE_CHECKING:
    from middlewared.api.current import CloudTaskAttributes
    from middlewared.service_exception import ValidationErrors


class S3RcloneRemote(BaseRcloneRemote[S3CredentialsModel]):
    credentials_schema = S3CredentialsModel

    name = "S3"
    title = "Amazon S3"

    buckets = True

    fast_list = True

    rclone_type = "s3"

    task_attributes = ["region", "encryption", "storage_class"]

    def get_bucket_location(self, credentials: S3CredentialsModel, bucket: str) -> str | None:
        # Only call this when the credentials have no region. Then AWS wants the request signed for us-east-1.
        endpoint = credentials.endpoint.strip().rstrip("/") or "https://s3.amazonaws.com"
        url = f"{endpoint}/{quote(bucket, safe='')}?location"
        access_key = credentials.access_key_id.get_secret_value()
        secret_key = credentials.secret_access_key.get_secret_value()

        if credentials.signatures_v2.get_secret_value():
            # AWS Signature Version 2, for old S3-compatible servers.
            date = formatdate(usegmt=True)
            string_to_sign = f"GET\n\n\n{date}\n{urlsplit(url).path}?location"
            signature = base64.b64encode(
                hmac.new(secret_key.encode(), string_to_sign.encode(), hashlib.sha1).digest()
            ).decode()
            r = requests.get(
                url,
                headers={"Date": date, "Authorization": f"AWS {access_key}:{signature}"},
                timeout=INTERNET_TIMEOUT,
                allow_redirects=False,
            )
            check_response(r)
        else:
            r = aws_request("GET", url, region="us-east-1", service="s3", access_key=access_key, secret_key=secret_key)

        # The response is <LocationConstraint>, which is empty for us-east-1.
        return ET.fromstring(r.content).text

    def validate_task_basic(
        self,
        attributes: CloudTaskAttributes,
        credentials: S3CredentialsModel,
        verrors: ValidationErrors,
    ) -> None:
        if attributes.encryption not in (None, "", "AES256"):
            verrors.add("encryption", 'Encryption should be null or "AES256"')

        if not credentials.skip_region.get_secret_value():
            if not credentials.region.get_secret_value().strip():
                attributes.region = self.get_bucket_location(credentials, attributes.bucket) or "us-east-1"

    def get_credentials_extra(self, credentials: S3CredentialsModel) -> dict[str, Any]:
        result: dict[str, Any] = {"provider": credentials.provider or "Other"}

        if credentials.endpoint.rstrip("/").endswith(".scw.cloud"):
            if credentials.max_upload_parts.get_secret_value() == 10000:
                result["max_upload_parts"] = 1000

        return result

    def get_task_extra(self, attributes: CloudTaskAttributes, credentials: S3CredentialsModel) -> dict[str, Any]:
        result: dict[str, Any] = dict(
            encryption=undefined,
            server_side_encryption=attributes.encryption or "",
            skip_region=undefined,
            signatures_v2=undefined,
        )

        if not credentials.skip_region.get_secret_value():
            if credentials.region.get_secret_value().strip():
                if not (attributes.region or "").strip():
                    result["region"] = credentials.region.get_secret_value()
            else:
                # Some legacy tasks have region=None, it's easier to fix it here than in migration
                result["region"] = attributes.region or "us-east-1"
        else:
            if credentials.signatures_v2.get_secret_value():
                result["region"] = "other-v2-signature"
            else:
                result["region"] = ""

        return result

    def get_restic_config(
        self,
        attributes: CloudTaskAttributes,
        credentials: S3CredentialsModel,
    ) -> tuple[str, dict[str, str]]:
        url = credentials.endpoint.rstrip("/")
        if not url:
            if region := attributes.region or credentials.region.get_secret_value():
                url = f"s3.{region}.amazonaws.com"
            else:
                url = "s3.amazonaws.com"

        env = {
            "AWS_ACCESS_KEY_ID": credentials.access_key_id.get_secret_value(),
            "AWS_SECRET_ACCESS_KEY": credentials.secret_access_key.get_secret_value(),
        }

        return url, env
