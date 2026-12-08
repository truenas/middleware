from __future__ import annotations

import errno
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse
import xml.etree.ElementTree as ET

from middlewared.api.current import StorjIxCredentialsModel
from middlewared.plugins.cloud.rclone.base import BaseRcloneRemote
from middlewared.service_exception import CallError
from middlewared.utils.aws import AWSClient, AWSError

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
        s3_client = AWSClient(
            "s3",
            user_agent="ix-storj-1",
            endpoint_url=str(credentials.endpoint),
            aws_access_key_id=credentials.access_key_id.get_secret_value(),
            aws_secret_access_key=credentials.secret_access_key.get_secret_value(),
        )
        # s3 bucket naming rules: https://docs.aws.amazon.com/AmazonS3/latest/userguide/bucketnamingrules.html
        try:
            s3_client.create_bucket(Bucket=name)
        except AWSError as e:
            if e.code == "BucketAlreadyExists":
                raise CallError(str(e), errno=errno.EEXIST)
            if e.code == "ParamValidationError":
                raise StorjIxError(
                    "The bucket name can only contain lowercase letters, numbers, and hyphens.", errno.EINVAL, str(e)
                )
            if e.code == "InvalidBucketName":
                raise StorjIxError(
                    "The bucket name must be between 3-63 characters in length and cannot contain uppercase.",
                    errno.EINVAL,
                    str(e),
                )
            raise

    def list_buckets(self, credentials: StorjIxCredentialsModel) -> list[Any]:
        r = AWSClient(
            "s3",
            endpoint_url=str(credentials.endpoint),
            aws_access_key_id=credentials.access_key_id.get_secret_value(),
            aws_secret_access_key=credentials.secret_access_key.get_secret_value(),
        ).request("GET", "/?attribution")

        return [
            {
                "name": bucket.findtext("{*}Name"),
                "time": bucket.findtext("{*}CreationDate"),
                "enabled": "ix-storj-1" in (bucket.findtext("{*}Attribution") or ""),
            }
            for bucket in ET.fromstring(r.content).iterfind(".//{*}Bucket")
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
