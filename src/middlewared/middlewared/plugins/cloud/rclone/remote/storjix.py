from __future__ import annotations

import errno
import io
import re
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse
import xml.etree.ElementTree as ET

from middlewared.api.current import StorjIxCredentialsModel
from middlewared.plugins.cloud.rclone.base import BaseRcloneRemote
from middlewared.service_exception import CallError
from middlewared.utils.aws import AWSError, aws_request

if TYPE_CHECKING:
    from middlewared.api.current import CloudTaskAttributes


class StorjIxError(CallError):
    pass


class StorjIxRcloneRemote(BaseRcloneRemote[StorjIxCredentialsModel]):
    credentials_schema = StorjIxCredentialsModel

    name = "STORJ_IX"
    title = "Storj"

    buckets = True
    can_create_bucket = True
    custom_list_buckets = True

    fast_list = True

    rclone_type = "s3"

    def create_bucket(self, credentials: StorjIxCredentialsModel, name: str) -> None:
        # This is the bucket name check that botocore made. The name goes into the URL path, so it must not
        # contain characters such as "/" or "?".
        if not re.fullmatch(r"[a-zA-Z0-9.\-_]{1,255}", name):
            raise StorjIxError(
                "The bucket name can only contain lowercase letters, numbers, and hyphens.", errno.EINVAL
            )

        # s3 bucket naming rules: https://docs.aws.amazon.com/AmazonS3/latest/userguide/bucketnamingrules.html
        try:
            aws_request(
                "PUT",
                f"{str(credentials.endpoint).rstrip('/')}/{name}",
                region="us-east-1",
                service="s3",
                access_key=credentials.access_key_id.get_secret_value(),
                secret_key=credentials.secret_access_key.get_secret_value(),
                # Storj uses this user agent to attribute the bucket to TrueNAS.
                headers={"User-Agent": "ix-storj-1"},
            )
        except AWSError as e:
            if e.code == "BucketAlreadyExists":
                raise CallError(str(e), errno=errno.EEXIST)
            if e.code == "InvalidBucketName":
                raise StorjIxError(
                    "The bucket name must be between 3-63 characters in length and cannot contain uppercase.",
                    errno.EINVAL,
                    str(e),
                )
            raise

    def list_buckets(self, credentials: StorjIxCredentialsModel) -> list[Any]:
        r = aws_request(
            "GET",
            f"{credentials.endpoint}?attribution",
            region="us-east-1",
            service="s3",
            access_key=credentials.access_key_id.get_secret_value(),
            secret_key=credentials.secret_access_key.get_secret_value(),
        )

        ns = "{http://s3.amazonaws.com/doc/2006-03-01/}"

        def text(bucket: ET.Element, tag: str) -> str | None:
            if (element := bucket.find(f"{ns}{tag}")) is not None:
                return element.text
            return None

        return [
            {
                "name": text(bucket, "Name"),
                "time": text(bucket, "CreationDate"),
                "enabled": "ix-storj-1" in (text(bucket, "Attribution") or ""),
            }
            for bucket in ET.parse(io.StringIO(r.text)).iter(f"{ns}Bucket")
        ]

    def get_credentials_extra(self, credentials: StorjIxCredentialsModel) -> dict[str, Any]:
        return {"endpoint": credentials.endpoint, "provider": "Other"}

    def get_task_extra(self, attributes: CloudTaskAttributes, credentials: StorjIxCredentialsModel) -> dict[str, Any]:
        # Storj recommended these settings
        return {
            "chunk_size": "64M",
            "disable_http2": "true",
            "upload_cutoff": "64M",
        }

    def get_restic_config(
        self,
        attributes: CloudTaskAttributes,
        credentials: StorjIxCredentialsModel,
    ) -> tuple[str, dict[str, str]]:
        env = {
            "AWS_ACCESS_KEY_ID": credentials.access_key_id.get_secret_value(),
            "AWS_SECRET_ACCESS_KEY": credentials.secret_access_key.get_secret_value(),
        }
        return urlparse(str(credentials.endpoint)).hostname or "", env
