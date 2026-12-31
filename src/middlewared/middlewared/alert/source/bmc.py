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
from middlewared.alert.shared_context import SharedContext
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
# A PSU alert opens a ticket with the support team, so do not make one for a failure that is over soon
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

    @classmethod
    def key_from_args(cls, args: Any) -> list[str]:
        # A different error of the same PSU is not a new alert, because each new alert opens a ticket.
        return [args["psu"]]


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

    return [event for group in asserted.values() for event in group]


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


def is_correctable_memory_error(event: SelEvent) -> bool:
    return (
        event.event_type == EventType.SENSOR_SPECIFIC and (event.sensor_type, event.offset) in CORRECTABLE_MEMORY_EVENTS
    )


def get_memory_alerts(events: list[SelEvent]) -> list[Alert[Any]]:
    threshold = utc_now() - timedelta(hours=24)
    datetimes = [get_time(i) for i in events if is_correctable_memory_error(i) and get_time(i) >= threshold]
    if len(datetimes) <= 10:
        return []

    return [Alert(CorrectableMemoryErrorAlert(count=len(datetimes)), datetime=max(datetimes))]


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


def get_psu_sensors(chassis: str, readings: Iterable[SensorReading]) -> list[SensorReading]:
    """Return the sensors that tell if the PSUs work."""
    if chassis.startswith("TRUENAS-F"):
        # Absent if the PSU has no power and also if it is not there
        return [i for i in readings if i.name.endswith("_PowerPrst")]

    return [i for i in readings if i.sensor_type == SensorType.POWER_SUPPLY]


def has_psu_failed(reading: SensorReading) -> bool | None:
    """Return `None` when the reading does not tell it.

    Both controllers read the status of the PSUs on a bus that is not shared. When they do this at the same time, a
    PSU can look like it is not there.
    """
    if reading.state == State.CRITICAL:
        return True

    if reading.event_type == EventType.SENSOR_SPECIFIC:
        # A predictive failure, or a PSU of the F-series that is absent
        if reading.state == State.WARNING:
            return True
        return False if reading.has_event(PowerSupplyEvent.PRESENCE) else None

    return None if reading.status is None else False


def get_psu_alerts(
    sensors: list[SensorReading], current_alerts: list[Alert[Any]], failed_since: dict[str, float]
) -> list[Alert[Any]]:
    """Return an alert for each PSU that failed `PSU_FAILURE_DELAY` seconds ago or earlier.

    `failed_since` has the start of each failure, and this function keeps it up to date.
    """
    now = time.monotonic()
    current = {i.instance.psu: i for i in current_alerts if isinstance(i.instance, PowerSupplyAlert)}
    alerts: list[Alert[Any]] = []
    for i in sensors:
        failed = has_psu_failed(i)
        if failed is None:
            if i.name in current:
                alerts.append(current[i.name])
        elif not failed:
            failed_since.pop(i.name, None)
        elif now - failed_since.setdefault(i.name, now) >= PSU_FAILURE_DELAY or i.name in current:
            is_critical = i.state == State.CRITICAL or i.sensor_type == SensorType.ENTITY_PRESENCE
            alerts.append(
                Alert(
                    PowerSupplyAlert(
                        id=current[i.name].instance.id if i.name in current else generate_token(16, url_safe=True),
                        psu=i.name,
                        state="Critical" if is_critical else "Warning",
                        errors=", ".join(i.events).lower(),
                    ),
                )
            )

    return alerts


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

        if len(version) < 2 or version >= [0, 30]:
            return []

    return [Alert(TrueNASMiniBMCAlert())]


class BMCAlertSource(AlertSource):
    """Every alert that needs the BMC. The BMC is slow, so they all use one read of it."""

    def __init__(self, middleware: Middleware) -> None:
        super().__init__(middleware)
        self.psu_failed_since: dict[str, float] = {}

    async def reconcile(self, current_alerts: list[Alert[Any]], shared_context: SharedContext) -> list[Alert[Any]]:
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

        alerts.extend(get_low_space_alerts(status.allocation))
        psu_alerts: list[Alert[Any]] = []
        reported_psus: list[str] = []
        has_sensor_alerts = (
            chassis.startswith("TRUENAS-R") or await self.middleware.call("failover.hardware") == "ECHOWARP"
        )
        if has_sensor_alerts:
            alerts.extend(get_sensor_alerts(status.readings))
        if has_sensor_alerts or chassis.startswith(("TRUENAS-F", "TRUENAS-H", "TRUENAS-V")):
            sensors = get_psu_sensors(chassis, status.readings)
            psu_alerts = get_psu_alerts(sensors, current_alerts, self.psu_failed_since)
            reported_psus = [i.instance.psu for i in psu_alerts]
            if await self.middleware.call("failover.status") == "BACKUP":
                # The active controller has the same PSUs and reports them. Two alerts could open two tickets.
                psu_alerts, reported_psus = [], [i.name for i in sensors]

        # The other sensors of `PSU_2_PowerPrst` have names such as `PSU2_V_IN`
        prefixes = tuple(i.removesuffix("PowerPrst").replace("PSU_", "PSU") for i in reported_psus)
        return alerts + psu_alerts + await self.get_sel_alerts(status, prefixes)

    async def get_sel_alerts(self, status: BMCStatus, reported: tuple[str, ...]) -> list[Alert[Any]]:
        """Return the alerts for the log.

        The sensors whose name starts with one of `reported` have a different alert, so their events do not get one.
        """
        events = remove_deasserted_events([i for i in status.events if should_alert(i)])
        alerts = get_memory_alerts(events)
        events = [i for i in events if not is_correctable_memory_error(i)]
        if not await self.call2(self.s.keyvalue.has_key, DISMISSED_DATETIME_KEY):
            # Prevent notifying about existing alerts on first install/upgrade. Do this even if no event needs an alert,
            # because the first one that does would look like an existing one later.
            newest = max((i.time for i in status.events if i.time is not None), default=datetime(1970, 1, 1))
            await self.call2(self.s.keyvalue.set, DISMISSED_DATETIME_KEY, newest)
            return alerts

        if not events:
            return alerts

        dismissed_datetime = (await self.call2(self.s.keyvalue.get, DISMISSED_DATETIME_KEY)).replace(tzinfo=None)
        events = [
            event
            for event in events
            if get_time(event) > dismissed_datetime and not str(event.sensor_name).startswith(reported)
        ]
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
