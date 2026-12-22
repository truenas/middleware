# Copyright (c) - iXsystems Inc. dba TrueNAS
#
# Licensed under the terms of the TrueNAS Enterprise License Agreement
# See the file LICENSE.IX for complete terms and conditions
from __future__ import annotations

from dataclasses import dataclass
import time
from typing import TYPE_CHECKING, Any

from truenas_pyipmi.sensors import SensorReading, State

from middlewared.alert.applicability import TRUENAS_HARDWARE
from middlewared.alert.base import (
    Alert,
    AlertCategory,
    AlertClass,
    AlertClassConfig,
    AlertLevel,
    AlertSource,
    UnavailableException,
)
from middlewared.service_exception import CallError
from middlewared.utils.crypto import generate_token

if TYPE_CHECKING:
    from middlewared.main import Middleware

# IPMI 2.0 tables 42-1 and 42-3
THRESHOLD_EVENT = 0x01
SENSOR_SPECIFIC_EVENT = 0x6F
POWER_SUPPLY = 0x08
# Bits of the status of a power supply and of a sensor with thresholds
PREDICTIVE_FAILURE = 1 << 2
LOWER_CRITICAL = 1 << 1 | 1 << 2


@dataclass(kw_only=True)
class SensorAlert(AlertClass):
    config = AlertClassConfig(
        category=AlertCategory.HARDWARE,
        level=AlertLevel.CRITICAL,
        title="Sensor Value Is Outside of Working Range",
        text="Sensor %(name)s is %(relative)s %(level)s value: %(value)s %(event)s",
        applies_to=TRUENAS_HARDWARE,
    )

    name: str
    relative: str
    level: str
    value: object
    event: str


@dataclass(kw_only=True)
class PowerSupplyAlert(AlertClass):
    config = AlertClassConfig(
        category=AlertCategory.HARDWARE,
        level=AlertLevel.CRITICAL,
        title="Power Supply Error",
        text=(
            "%(psu)s is %(state)s showing: %(errors)s. Contact support. Incident ID: %(id)s"
        ),
        applies_to=TRUENAS_HARDWARE,
        proactive_support=True,
        proactive_support_notify_gone=True,
    )

    id: str
    psu: str
    state: str
    errors: str


async def get_readings(middleware: Middleware) -> tuple[SensorReading, ...]:
    """Read the sensors of the M-series and the R-series. The other platforms do not have these alerts."""
    product: str = (await middleware.call("system.dmidecode_info"))["system-product-name"]
    if not product.startswith("TRUENAS-R") and await middleware.call("failover.hardware") != "ECHOWARP":
        return ()

    try:
        readings: tuple[SensorReading, ...] = await middleware.call("ipmi.sensors.readings")
    except CallError as e:
        # Keep the present alerts while the BMC does not answer
        middleware.logger.warning("IPMI sensor alert: %s", e)
        raise UnavailableException() from e

    return readings


def is_failed_psu(reading: SensorReading) -> bool:
    if reading.sensor_type != POWER_SUPPLY or reading.status is None:
        return False

    return reading.state == State.CRITICAL or (
        reading.event_type == SENSOR_SPECIFIC_EVENT and bool(reading.status & PREDICTIVE_FAILURE)
    )


class PsuAlertSource(AlertSource):
    applies_to = TRUENAS_HARDWARE

    def __init__(self, middleware: Middleware) -> None:
        super().__init__(middleware)
        self.failed_since: float | None = None
        self.incident_id: str | None = None
        self._30mins = 30 * 60

    async def check(self) -> list[Alert[Any]]:
        failed = [i for i in await get_readings(self.middleware) if is_failed_psu(i)]
        if not failed:
            self.failed_since = self.incident_id = None
            return []

        if self.failed_since is None:
            self.failed_since = time.monotonic()

        # Both controllers read the status of the PSUs on a bus that is not shared, so a single reading can be wrong.
        # We assume a PSU alert that has been around longer than 30mins is justification for opening up a proactive
        # ticket.
        if time.monotonic() - self.failed_since < self._30mins:
            raise UnavailableException()

        if self.incident_id is None:
            self.incident_id = generate_token(16, url_safe=True)

        return [
            Alert(
                PowerSupplyAlert(
                    id=self.incident_id,
                    psu=i.name,
                    state="Critical" if i.state == State.CRITICAL else "Warning",
                    errors=", ".join(i.events).lower(),
                ),
            )
            for i in failed
        ]


class SensorsAlertSource(AlertSource):
    applies_to = TRUENAS_HARDWARE

    async def check(self) -> list[Alert[Any]] | Alert[Any]:
        for i in await get_readings(self.middleware):
            if (
                i.sensor_type != POWER_SUPPLY
                and i.event_type == THRESHOLD_EVENT
                and i.state == State.CRITICAL
                and i.value is not None
                and i.status is not None
            ):
                return Alert(
                    SensorAlert(
                        name=i.name,
                        relative="below" if i.status & LOWER_CRITICAL else "above",
                        level="critical",
                        value=f"{i.value:.2f}",
                        event=", ".join(i.events).lower(),
                    ),
                )

        return []
