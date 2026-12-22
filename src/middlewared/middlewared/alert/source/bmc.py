# Copyright (c) - iXsystems Inc. dba TrueNAS
#
# Licensed under the terms of the TrueNAS Enterprise License Agreement
# See the file LICENSE.IX for complete terms and conditions
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
import time
from typing import TYPE_CHECKING, Any

from truenas_pyipmi.events import (
    CableEvent,
    EventType,
    FirmwareEvent,
    MemoryEvent,
    PowerSupplyEvent,
    PowerUnitEvent,
    ProcessorEvent,
    RedundancyEvent,
    SensorType,
    SystemEvent,
)
from truenas_pyipmi.sel import SelAllocation, SelEvent
from truenas_pyipmi.sensors import SensorReading, State, ThresholdStatus

from middlewared.alert.applicability import MINI_HARDWARE, TRUENAS_HARDWARE
from middlewared.alert.base import (
    Alert,
    AlertCategory,
    AlertClass,
    AlertClassConfig,
    AlertLevel,
    AlertSource,
    DismissableAlertClass,
)
from middlewared.service_exception import CallError
from middlewared.utils.crypto import generate_token
from middlewared.utils.time_utils import utc_now

if TYPE_CHECKING:
    from middlewared.main import Middleware
    from middlewared.plugins.ipmi_.utils import BMCStatus

DISMISSED_DATETIME_KEY = "alert:ipmi_sel:dismissed_datetime"
MINI_FIRMWARE_URL = (
    "https://www.truenas.com/docs/hardware/legacyhardware/miniseries/freenas-minis-2nd-gen/freenasminibmcwatchdog/"
)
PSU_FAILURE_DELAY = 30 * 60

THRESHOLD_SENSOR_TYPES = frozenset((SensorType.TEMPERATURE, SensorType.VOLTAGE, SensorType.CURRENT, SensorType.FAN))
# Every event of these sensors is an alert
ALERT_SENSOR_TYPES = THRESHOLD_SENSOR_TYPES | {
    SensorType.PHYSICAL_SECURITY,
    SensorType.PLATFORM_SECURITY,
    SensorType.PROCESSOR,
    SensorType.POWER_SUPPLY,
    SensorType.MEMORY,
    SensorType.CRITICAL_INTERRUPT,
    SensorType.MANAGEMENT_SUBSYSTEM,
    SensorType.BATTERY,
}
# Only these events of other sensors are an alert
ALERT_EVENTS = frozenset(
    (
        (SensorType.POWER_UNIT, PowerUnitEvent.SOFT_POWER_CONTROL_FAILURE),
        (SensorType.POWER_UNIT, PowerUnitEvent.FAILURE),
        (SensorType.POWER_UNIT, PowerUnitEvent.PREDICTIVE_FAILURE),
        (SensorType.SYSTEM_FIRMWARE, FirmwareEvent.ERROR),
        (SensorType.SYSTEM_EVENT, SystemEvent.UNDETERMINED_HARDWARE_FAILURE),
        (SensorType.CABLE, CableEvent.CONFIGURATION_ERROR),
    )
)
IGNORED_EVENTS = frozenset(
    (
        (SensorType.PROCESSOR, ProcessorEvent.PRESENCE),
        (SensorType.POWER_SUPPLY, PowerSupplyEvent.PRESENCE),
    )
)
CORRECTABLE_MEMORY_EVENTS = frozenset(
    (
        (SensorType.MEMORY, MemoryEvent.CORRECTABLE_ERROR),
        (SensorType.MEMORY, MemoryEvent.CORRECTABLE_ERROR_LIMIT),
    )
)
# These platforms overwrite the oldest event of the log, so it is always full after some time
OVERWRITES_LOG = (
    "TRUENAS-F",
    "TRUENAS-H",
    "TRUENAS-R20",
    "TRUENAS-R30",
    "TRUENAS-R60",
    "TRUENAS-V",
)


@dataclass(kw_only=True)
class CorrectableMemoryErrorAlert(AlertClass):
    config = AlertClassConfig(
        category=AlertCategory.HARDWARE,
        level=AlertLevel.WARNING,
        title="Correctable Memory Errors",
        text="%(count)s correctable memory errors occurred in the last 24 hours.",
    )

    count: int

    @classmethod
    def key_from_args(cls, args: Any) -> Any:
        # We're not interested in receiving any notifications if the count changes.
        return None


@dataclass(kw_only=True)
class IPMISELAlert(DismissableAlertClass):
    config = AlertClassConfig(
        category=AlertCategory.HARDWARE,
        level=AlertLevel.WARNING,
        title="IPMI System Event",
        text="Sensor: '%(name)s' had an '%(event_direction)s' (%(event)s)",
    )

    name: str
    event_direction: str
    event: str
    dt_iso: str

    @classmethod
    def key_from_args(cls, args: Any) -> list[str]:
        return [args["name"], args["event_direction"], args["event"], args["dt_iso"]]

    @classmethod
    async def dismiss(cls, middleware: Any, alerts: list[Alert[Any]], alert: Alert[Any]) -> list[Alert[Any]]:
        datetimes = [a.datetime for a in alerts if a.datetime <= alert.datetime]
        if await middleware.call2(middleware.services.keyvalue.has_key, DISMISSED_DATETIME_KEY):
            d = await middleware.call2(middleware.services.keyvalue.get, DISMISSED_DATETIME_KEY)
            d = d.replace(tzinfo=None)
            datetimes.append(d)

        await middleware.call2(middleware.services.keyvalue.set, DISMISSED_DATETIME_KEY, max(datetimes))
        return [a for a in alerts if a.datetime > alert.datetime]


@dataclass(kw_only=True)
class IPMISELSpaceLeftAlert(AlertClass):
    config = AlertClassConfig(
        category=AlertCategory.HARDWARE,
        level=AlertLevel.WARNING,
        title="IPMI System Event Log Low Space Left",
        text="IPMI System Event Log low space left: %(free)s (%(used)s).",
    )

    free: str
    used: str

    @classmethod
    def key_from_args(cls, args: Any) -> None:
        return None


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
        text=("%(psu)s is %(state)s showing: %(errors)s. Contact support. Incident ID: %(id)s"),
        applies_to=TRUENAS_HARDWARE,
        proactive_support=True,
        proactive_support_notify_gone=True,
    )

    id: str
    psu: str
    state: str
    errors: str


class TrueNASMiniBMCAlert(AlertClass):
    config = AlertClassConfig(
        category=AlertCategory.HARDWARE,
        level=AlertLevel.CRITICAL,
        title="Critical IPMI Firmware Update Available",
        text=(
            "A critical IPMI firmware update is available for this system. Please see "
            f'<a href="{MINI_FIRMWARE_URL}" target="_blank">'
            "ASRock Rack C2750D4I BMC Watchdog Issue</a> for details."
        ),
        applies_to=MINI_HARDWARE,
    )


def should_alert(event: SelEvent) -> bool:
    if event.time is None or event.sensor_type is None:
        # Not a sensor event or the BMC logged it before its clock was set
        return False

    if event.event_type == EventType.REDUNDANCY:
        return event.offset != RedundancyEvent.FULLY_REDUNDANT

    if event.event_type == EventType.SENSOR_SPECIFIC:
        code = (event.sensor_type, event.offset)
        if code in IGNORED_EVENTS:
            return False
        if code in ALERT_EVENTS:
            return True

    return event.sensor_type in ALERT_SENSOR_TYPES


def get_time(event: SelEvent) -> datetime:
    assert event.time is not None  # `should_alert` drops these events
    return event.time


def remove_deasserted_events(events: list[SelEvent]) -> list[SelEvent]:
    # TODO: a sensor that goes on and off all the time never causes an alert. Investigate if it should.
    asserted: defaultdict[tuple[Any, ...], list[SelEvent]] = defaultdict(list)
    for event in events:
        key = (event.sensor_name, event.sensor_type, event.event_type, event.offset)
        if event.asserted:
            asserted[key].append(event)
        else:
            asserted.pop(key, None)

    remaining = {event.record_id for group in asserted.values() for event in group}
    return [event for event in events if event.record_id in remaining]


def remove_orphaned_assertions(events: list[SelEvent], readings: Iterable[SensorReading]) -> list[SelEvent]:
    # A BMC that is powered off when a threshold sensor recovers will never
    # log the matching deassertion, so `remove_deasserted_events` cannot
    # clear the assertion. If the live sensor is healthy, the condition is
    # resolved regardless of what the SEL says.
    # Limited to threshold sensors because a healthy discrete sensor does
    # not imply past assertions are stale.
    healthy_sensors = {
        i.name
        for i in readings
        # We only make alerts for critical thresholds
        if i.state == State.NOMINAL or (i.state == State.WARNING and i.event_type == EventType.THRESHOLD)
    }
    return [i for i in events if not (i.sensor_type in THRESHOLD_SENSOR_TYPES and i.sensor_name in healthy_sensors)]


def pop_correctable_memory_error_alert(
    threshold: datetime,
    events: list[SelEvent],
) -> tuple[list[Alert[Any]], list[SelEvent]]:
    datetimes: list[datetime] = []
    remaining = []
    for event in events:
        code = (event.sensor_type, event.offset)
        if event.event_type == EventType.SENSOR_SPECIFIC and code in CORRECTABLE_MEMORY_EVENTS:
            if (event_time := get_time(event)) >= threshold:
                datetimes.append(event_time)
        else:
            remaining.append(event)

    count = len(datetimes)
    if count > 10:
        return [Alert(CorrectableMemoryErrorAlert(count=count), datetime=max(datetimes))], remaining
    else:
        return [], remaining


def get_low_space_alerts(allocation: SelAllocation | None) -> list[Alert[Any]]:
    if allocation is None:
        return []

    used_units = allocation.units - allocation.free_units
    if used_units <= allocation.units * 0.9:
        return []

    return [
        Alert(
            IPMISELSpaceLeftAlert(
                free=f"{allocation.free_units * allocation.unit_bytes} bytes free",
                used=f"{used_units * allocation.unit_bytes} bytes used",
            ),
        )
    ]


def is_failed_psu(reading: SensorReading) -> bool:
    if reading.sensor_type != SensorType.POWER_SUPPLY:
        return False

    return reading.state == State.CRITICAL or (
        reading.event_type == EventType.SENSOR_SPECIFIC and reading.has_event(PowerSupplyEvent.PREDICTIVE_FAILURE)
    )


def get_psu_alerts(failed: list[SensorReading], incident_id: str) -> list[Alert[Any]]:
    return [
        Alert(
            PowerSupplyAlert(
                id=incident_id,
                psu=i.name,
                state="Critical" if i.state == State.CRITICAL else "Warning",
                errors=", ".join(i.events).lower(),
            ),
        )
        for i in failed
    ]


def get_incident_id(alerts: list[Alert[Any]]) -> str | None:
    """Return the ID that the present alerts for the power supplies have."""
    return next((i.instance.id for i in alerts if isinstance(i.instance, PowerSupplyAlert)), None)


def get_sensor_alerts(readings: Iterable[SensorReading]) -> list[Alert[Any]]:
    for i in readings:
        if (
            i.sensor_type != SensorType.POWER_SUPPLY
            and i.event_type == EventType.THRESHOLD
            and i.state == State.CRITICAL
            and i.value is not None
        ):
            below = i.has_event(ThresholdStatus.LOWER_CRITICAL) or i.has_event(ThresholdStatus.LOWER_NON_RECOVERABLE)
            return [
                Alert(
                    SensorAlert(
                        name=i.name,
                        relative="below" if below else "above",
                        level="critical",
                        value=f"{i.value:.2f}",
                        event=", ".join(i.events).lower(),
                    ),
                )
            ]

    return []


def get_mini_bmc_alerts(firmware_version: str | None) -> list[Alert[Any]]:
    if firmware_version is not None:
        try:
            version = [int(i) for i in firmware_version.split(".")]
        except ValueError:
            return []

        if len(version) < 2 or not (version[0] == 0 and version[1] < 30):
            return []

    return [Alert(TrueNASMiniBMCAlert())]


class BMCAlertSource(AlertSource):
    """Every alert that needs the BMC. The BMC is slow, so they all use one read of it."""

    def __init__(self, middleware: Middleware) -> None:
        super().__init__(middleware)
        self.psu_failed_since: float | None = None

    async def reconcile(self, current_alerts: list[Alert[Any]]) -> list[Alert[Any]]:
        if not await self.call2(self.s.truenas.is_ix_hardware):
            return []

        try:
            status: BMCStatus | None = await self.middleware.call("ipmi.status")
        except CallError as e:
            # Keep the present alerts while the BMC does not answer
            self.middleware.logger.warning("BMC alerts: %s", e)
            return current_alerts

        alerts: list[Alert[Any]] = []
        chassis = await self.call2(self.s.truenas.get_chassis_hardware)
        if chassis.startswith("FREENAS-MINI"):
            dmi = await self.middleware.call("system.dmidecode_info")
            if dmi["baseboard-product-name"] == "C2750D4I":
                alerts.extend(get_mini_bmc_alerts(status.firmware_version if status else None))

        if status is None:
            return alerts

        alerts.extend(await self.get_sel_alerts(status))
        if not chassis.startswith(OVERWRITES_LOG):
            alerts.extend(get_low_space_alerts(status.allocation))

        # The other platforms do not have these alerts
        if chassis.startswith("TRUENAS-R") or await self.middleware.call("failover.hardware") == "ECHOWARP":
            alerts.extend(get_sensor_alerts(status.readings))
            failed_psus = [i for i in status.readings if is_failed_psu(i)]
            if incident_id := self.get_psu_incident_id(bool(failed_psus), get_incident_id(current_alerts)):
                alerts.extend(get_psu_alerts(failed_psus, incident_id))

        return alerts

    async def get_sel_alerts(self, status: BMCStatus) -> list[Alert[Any]]:
        alerts, events = pop_correctable_memory_error_alert(
            utc_now() - timedelta(hours=24),
            remove_deasserted_events([i for i in status.events if should_alert(i)]),
        )
        if not events:
            return alerts

        if await self.call2(self.s.keyvalue.has_key, DISMISSED_DATETIME_KEY):
            dismissed_datetime = (await self.call2(self.s.keyvalue.get, DISMISSED_DATETIME_KEY)).replace(tzinfo=None)
        else:
            # Prevent notifying about existing alerts on first install/upgrade
            dismissed_datetime = max(get_time(event) for event in events)
            await self.call2(self.s.keyvalue.set, DISMISSED_DATETIME_KEY, dismissed_datetime)

        events = [event for event in events if get_time(event) > dismissed_datetime]
        for event in sorted(remove_orphaned_assertions(events, status.readings), key=get_time):
            alerts.append(
                Alert(
                    IPMISELAlert(
                        name=str(event.sensor_name),
                        event_direction="Assertion Event",
                        event=" ; ".join((event.text, *event.details)),
                        dt_iso=get_time(event).isoformat(),
                    ),
                    datetime=get_time(event),
                )
            )

        return alerts

    def get_psu_incident_id(self, failed: bool, incident_id: str | None) -> str | None:
        """Return the ID for the alerts of the failed power supplies, or `None` if it is not time for them.

        Both controllers read the status of the PSUs on a bus that is not shared, so a single reading can be wrong. We
        assume a PSU alert that has been around longer than 30mins is justification for opening up a proactive ticket.
        """
        if not failed:
            self.psu_failed_since = None
            return None

        if self.psu_failed_since is None:
            self.psu_failed_since = time.monotonic()

        if incident_id is None and time.monotonic() - self.psu_failed_since >= PSU_FAILURE_DELAY:
            incident_id = generate_token(16, url_safe=True)

        return incident_id
