from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import requests

from middlewared.alert.base import Alert, ThreadedAlertService
from middlewared.api.current import InfluxDBServiceModel
from middlewared.utils.network import INTERNET_TIMEOUT

EPOCH = datetime(1970, 1, 1)


def escape_measurement(value: str) -> str:
    return value.replace("\\", "\\\\").replace(" ", "\\ ").replace(",", "\\,").replace("=", "\\=").replace("\n", "\\n")


def quote_string(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


def make_line(measurement: str, formatted: str, dt: datetime) -> str:
    """Build one InfluxDB line protocol entry. `dt` is naive UTC."""
    nanoseconds = (dt - EPOCH) // timedelta(microseconds=1) * 1000
    return f"{escape_measurement(measurement)} formatted={quote_string(formatted)} {nanoseconds}\n"


class InfluxDBAlertService(ThreadedAlertService[InfluxDBServiceModel]):
    title = "InfluxDB"

    def send_sync(self, alerts: list[Alert[Any]], gone_alerts: list[Alert[Any]], new_alerts: list[Alert[Any]]) -> None:
        if not alerts:
            return

        r = requests.post(
            f"http://{self.attributes.host}:8086/write",
            params={"db": self.attributes.database},
            auth=(self.attributes.username, self.attributes.password.get_secret_value()),
            headers={"Content-Type": "application/octet-stream"},
            data="".join(make_line(self.attributes.series_name, a.formatted, a.datetime) for a in alerts).encode(),
            timeout=INTERNET_TIMEOUT,
        )
        r.raise_for_status()
