from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import IntEnum
from typing import Any

from truenas_pyipmi.sel import SelEvent
from truenas_pyipmi.sensors import SensorReading, State

from middlewared.alert.base import (
    Alert,
    AlertCategory,
    AlertClass,
    AlertClassConfig,
    AlertLevel,
    AlertSource,
    DismissableAlertClass,
    UnavailableException,
)
from middlewared.alert.schedule import IntervalSchedule
from middlewared.service_exception import CallError
from middlewared.utils.time_utils import utc_now


class SensorType(IntEnum):
    """The sensor types that we make alerts for. IPMI 2.0 table 42-3."""

    TEMPERATURE = 0x01
    VOLTAGE = 0x02
    CURRENT = 0x03
    FAN = 0x04
    PHYSICAL_SECURITY = 0x05
    PLATFORM_SECURITY = 0x06
    PROCESSOR = 0x07
    POWER_SUPPLY = 0x08
    POWER_UNIT = 0x09
    MEMORY = 0x0C
    SYSTEM_FIRMWARE = 0x0F
    SYSTEM_EVENT = 0x12
    CRITICAL_INTERRUPT = 0x13
    CABLE = 0x1B
    MANAGEMENT_SUBSYSTEM = 0x28
    BATTERY = 0x29


# IPMI 2.0 table 42-1
THRESHOLD_EVENT = 0x01
REDUNDANCY_EVENT = 0x0B
SENSOR_SPECIFIC_EVENT = 0x6F

THRESHOLD_SENSOR_TYPES = frozenset(
    (SensorType.TEMPERATURE, SensorType.VOLTAGE, SensorType.CURRENT, SensorType.FAN)
)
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
# Only these events of other sensors are an alert. The number is the offset of the event.
ALERT_EVENTS = frozenset((
    (SensorType.POWER_UNIT, 5),  # Soft power control failure
    (SensorType.POWER_UNIT, 6),  # Failure detected
    (SensorType.POWER_UNIT, 7),  # Predictive failure
    (SensorType.SYSTEM_FIRMWARE, 0),  # System firmware error
    (SensorType.SYSTEM_EVENT, 2),  # Undetermined system hardware failure
    (SensorType.CABLE, 1),  # Incorrect cable connected
))
IGNORED_EVENTS = frozenset((
    (SensorType.PROCESSOR, 7),  # Presence detected
    (SensorType.POWER_SUPPLY, 0),  # Presence detected
))
CORRECTABLE_MEMORY_EVENTS = frozenset((
    (SensorType.MEMORY, 0),  # Correctable memory error
    (SensorType.MEMORY, 5),  # Correctable memory error logging limit reached
))


def should_alert(event: SelEvent) -> bool:
    if event.time is None or event.sensor_type is None:
        # Not a sensor event or the BMC logged it before its clock was set
        return False

    if event.event_type == REDUNDANCY_EVENT:
        return event.offset != 0  # Fully redundant

    if event.event_type == SENSOR_SPECIFIC_EVENT:
        code = (event.sensor_type, event.offset)
        if code in IGNORED_EVENTS:
            return False
        if code in ALERT_EVENTS:
            return True

    return event.sensor_type in ALERT_SENSOR_TYPES


def get_time(event: SelEvent) -> datetime:
    assert event.time is not None  # `should_alert` drops these events
    return event.time


def is_threshold_sensor_assertion_event(event: SelEvent) -> bool:
    return bool(event.asserted) and event.sensor_type in THRESHOLD_SENSOR_TYPES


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


def get_healthy_sensors(readings: Iterable[SensorReading]) -> set[str]:
    """Return the names of the sensors that have no problem now. We only make alerts for critical thresholds."""
    return {
        i.name
        for i in readings
        if i.state == State.NOMINAL or (i.state == State.WARNING and i.event_type == THRESHOLD_EVENT)
    }


def remove_orphaned_assertions(events: list[SelEvent], healthy_sensors: set[str]) -> list[SelEvent]:
    # A BMC that is powered off when a threshold sensor recovers will never
    # log the matching deassertion, so `remove_deasserted_events` cannot
    # clear the assertion. If the live sensor is healthy, the condition is
    # resolved regardless of what the SEL says.
    # Limited to threshold sensors because a healthy discrete sensor does
    # not imply past assertions are stale.
    return [i for i in events if not (is_threshold_sensor_assertion_event(i) and i.sensor_name in healthy_sensors)]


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


def pop_correctable_memory_error_alert(
    threshold: datetime, events: list[SelEvent],
) -> tuple[Alert[CorrectableMemoryErrorAlert] | None, list[SelEvent]]:
    datetimes: list[datetime] = []
    remaining = []
    for event in events:
        if event.event_type == SENSOR_SPECIFIC_EVENT and (event.sensor_type, event.offset) in CORRECTABLE_MEMORY_EVENTS:
            if (time := get_time(event)) >= threshold:
                datetimes.append(time)
        else:
            remaining.append(event)

    count = len(datetimes)
    if count > 10:
        return Alert(CorrectableMemoryErrorAlert(count=count), datetime=max(datetimes)), remaining
    else:
        return None, remaining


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
        return [args['name'], args['event_direction'], args['event'], args['dt_iso']]

    @classmethod
    async def dismiss(cls, middleware: Any, alerts: list[Alert[Any]], alert: Alert[Any]) -> list[Alert[Any]]:
        datetimes = [a.datetime for a in alerts if a.datetime <= alert.datetime]
        if await middleware.call2(middleware.services.keyvalue.has_key, IPMISELAlertSource.dismissed_datetime_kv_key):
            d = await middleware.call2(
                middleware.services.keyvalue.get, IPMISELAlertSource.dismissed_datetime_kv_key,
            )
            d = d.replace(tzinfo=None)
            datetimes.append(d)

        await middleware.call2(
            middleware.services.keyvalue.set,
            IPMISELAlertSource.dismissed_datetime_kv_key,
            max(datetimes),
        )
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


class IPMISELAlertSource(AlertSource):
    schedule = IntervalSchedule(timedelta(minutes=5))
    dismissed_datetime_kv_key = "alert:ipmi_sel:dismissed_datetime"

    async def produce_sel_elist_alerts(self) -> list[Alert[Any]]:
        events = remove_deasserted_events([i for i in await self.middleware.call("ipmi.sel.events") if should_alert(i)])

        alerts: list[Alert[Any]] = []
        correctable_memory_error_alert, events = pop_correctable_memory_error_alert(
            utc_now() - timedelta(hours=24),
            events,
        )
        if correctable_memory_error_alert:
            alerts.append(correctable_memory_error_alert)

        if not events:
            return alerts

        if await self.call2(self.s.keyvalue.has_key, self.dismissed_datetime_kv_key):
            dismissed_datetime = (
                (await self.call2(self.s.keyvalue.get, self.dismissed_datetime_kv_key)).replace(tzinfo=None)
            )
        else:
            # Prevent notifying about existing alerts on first install/upgrade
            dismissed_datetime = max(get_time(event) for event in events)
            await self.call2(self.s.keyvalue.set, self.dismissed_datetime_kv_key, dismissed_datetime)

        events = [event for event in events if get_time(event) > dismissed_datetime]
        if any(is_threshold_sensor_assertion_event(event) for event in events):
            readings = await self.middleware.call("ipmi.sensors.readings")
            events = remove_orphaned_assertions(events, get_healthy_sensors(readings))

        alerts_by_key = {}
        for event in sorted(events, key=get_time):
            alert = Alert(
                IPMISELAlert(
                    name=str(event.sensor_name),
                    event_direction="Assertion Event",
                    event=" ; ".join((event.text, *event.details)),
                    dt_iso=get_time(event).isoformat(),
                ),
                datetime=get_time(event),
            )
            alerts_by_key[alert.key] = alert

        return alerts + list(alerts_by_key.values())

    async def produce_sel_low_space_alert(self) -> Alert[Any] | None:
        if (space := await self.middleware.call("ipmi.sel.space")) is None or (allocation := space[1]) is None:
            return None

        used_units = allocation.units - allocation.free_units
        if used_units <= allocation.units * 0.9:
            return None

        return Alert(
            IPMISELSpaceLeftAlert(
                free=f"{allocation.free_units * allocation.unit_bytes} bytes free",
                used=f"{used_units * allocation.unit_bytes} bytes used",
            ),
        )

    async def check(self) -> list[Alert[Any]] | None:
        if not await self.call2(self.s.truenas.is_ix_hardware):
            return None

        try:
            alerts = await self.produce_sel_elist_alerts()

            platform = await self.call2(self.s.truenas.get_chassis_hardware)
            if platform.startswith(
                (
                    'TRUENAS-F',
                    'TRUENAS-H',
                    'TRUENAS-R20',
                    'TRUENAS-R30',
                    'TRUENAS-R60',
                    'TRUENAS-V'
                )
            ):
                # the f, h, r20/30/60, and v platforms use a FIFO for sel so it will
                # never "run out of space" since the newest log overwrites
                # the oldest log
                return alerts

            if (low_space_alert := await self.produce_sel_low_space_alert()) is not None:
                alerts.append(low_space_alert)
        except CallError as e:
            # Keep the present alerts while the BMC does not answer
            self.middleware.logger.warning("IPMI SEL alert: %s", e)
            raise UnavailableException() from e

        return alerts
