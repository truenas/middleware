from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlencode

from middlewared.alert.base import Alert, ThreadedAlertService
from middlewared.api.current import AWSSNSServiceModel
from middlewared.service_exception import CallError
from middlewared.utils.aws import aws_request


class AWSSNSAlertService(ThreadedAlertService[AWSSNSServiceModel]):
    title = "AWS SNS"

    def send_sync(self, alerts: list[Alert[Any]], gone_alerts: list[Alert[Any]], new_alerts: list[Alert[Any]]) -> None:
        region = self.attributes.region
        # The region goes into the host name, so it must not change the URL.
        if not re.fullmatch(r"[a-z0-9-]+", region):
            raise CallError(f"{region!r}: invalid AWS region")
        # The China regions use a different domain.
        host = f"sns.{region}.amazonaws.com" + (".cn" if region.startswith("cn-") else "")

        aws_request(
            "POST",
            f"https://{host}/",
            region=region,
            service="sns",
            access_key=self.attributes.aws_access_key_id,
            secret_key=self.attributes.aws_secret_access_key.get_secret_value(),
            body=urlencode(
                {
                    "Action": "Publish",
                    "Version": "2010-03-31",
                    "TopicArn": self.attributes.topic_arn,
                    "Subject": "Alerts",
                    "Message": self._format_alerts_sync(alerts, gone_alerts, new_alerts),
                }
            ).encode(),
            headers={"Content-Type": "application/x-www-form-urlencoded; charset=utf-8"},
        )
