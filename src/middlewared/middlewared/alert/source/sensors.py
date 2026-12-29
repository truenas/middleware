# Copyright (c) - iXsystems Inc. dba TrueNAS
#
# Licensed under the terms of the TrueNAS Enterprise License Agreement
# See the file LICENSE.IX for complete terms and conditions

import time

from middlewared.alert.applicability import TRUENAS_HARDWARE
from middlewared.alert.base import (
    AlertClass,
    AlertCategory,
    AlertLevel,
    AlertSource,
    Alert,
)
from middlewared.utils.crypto import generate_token

# A PSU alert opens a ticket with the support team, so do not make one for a failure that is over soon
PSU_FAILURE_DELAY = 30 * 60


class SensorAlertClass(AlertClass):
    category = AlertCategory.HARDWARE
    level = AlertLevel.CRITICAL
    title = "Sensor Value Is Outside of Working Range"
    text = "Sensor %(name)s is %(relative)s %(level)s value: %(value)s %(event)s"
    applies_to = TRUENAS_HARDWARE


class PowerSupplyAlertClass(AlertClass):
    category = AlertCategory.HARDWARE
    level = AlertLevel.CRITICAL
    title = "Power Supply Error"
    text = (
        "%(psu)s is %(state)s showing: %(errors)s. Contact support. Incident ID: %(id)s"
    )
    applies_to = TRUENAS_HARDWARE
    proactive_support = True
    proactive_support_notify_gone = True


def get_psu_sensors(chassis, sensors):
    """Return the sensors that tell if the PSUs work."""
    if chassis.startswith("TRUENAS-F"):
        # Absent if the PSU has no power and also if it is not there
        return [i for i in sensors if i["name"].endswith("_PowerPrst")]

    return [i for i in sensors if i["type"] == "Power Supply"]


def has_psu_failed(sensor):
    """Return `None` when the reading does not tell it.

    Both controllers read the status of the PSUs on a bus that is not shared. When they do this at the same time, a
    PSU can look like it is not there.
    """
    # Only "Critical" is a failure. A PSU that works but is in standby has the state "Warning".
    if sensor["state"] == "Critical":
        return True

    # Most PSU sensors only have events and never have a number as their reading
    if (
        sensor["reading"] != "N/A" or
        "presence detected" in sensor["event"] or
        "entity present" in sensor["event"]
    ):
        return False

    return None


class PsuAlertSource(AlertSource):
    applies_to = TRUENAS_HARDWARE

    def __init__(self, middleware):
        super().__init__(middleware)
        self.failed_since = {}

    async def reconcile(self, current_alerts):
        chassis = await self.middleware.call("truenas.get_chassis_hardware")
        if (
            not chassis.startswith(("TRUENAS-F", "TRUENAS-H", "TRUENAS-R", "TRUENAS-V")) and
            # m-series
            await self.middleware.call("failover.hardware") != "ECHOWARP"
        ):
            return []

        current = {i.args["psu"]: i for i in current_alerts if i.klass is PowerSupplyAlertClass}
        sensors = get_psu_sensors(chassis, await self.middleware.call("ipmi.sensors.query"))
        if not sensors:
            # Keep the present alerts while the BMC does not answer
            return list(current.values())

        alerts = []
        now = time.monotonic()
        for i in sensors:
            name = i["name"]
            failed = has_psu_failed(i)
            if failed is None:
                if name in current:
                    alerts.append(current[name])
            elif not failed:
                self.failed_since.pop(name, None)
            elif now - self.failed_since.setdefault(name, now) >= PSU_FAILURE_DELAY or name in current:
                alerts.append(
                    Alert(
                        PowerSupplyAlertClass,
                        {
                            "id": current[name].args["id"] if name in current else generate_token(16, url_safe=True),
                            "psu": name,
                            "state": i["state"],
                            "errors": ", ".join(i["event"]),
                        },
                        # A different error of the same PSU is not a new alert, because each new alert opens a ticket
                        key=[name],
                    )
                )

        if await self.middleware.call("failover.status") == "BACKUP":
            # The active controller has the same PSUs and reports them. Two alerts could open two tickets.
            return []

        return alerts


class SensorsAlertSource(AlertSource):
    applies_to = TRUENAS_HARDWARE

    async def should_alert(self):
        if (await self.middleware.call("system.dmidecode_info"))[
            "system-product-name"
        ].startswith("TRUENAS-R"):
            # r-series
            return True
        elif await self.middleware.call("failover.hardware") == "ECHOWARP":
            # m-series
            return True

        return False

    async def check(self):
        alerts = []
        if not await self.should_alert():
            return alerts

        for sensor in await self.middleware.call("ipmi.sensors.query"):
            if (
                sensor["type"] != "Power Supply" and
                sensor["state"] != "Nominal" and
                sensor["reading"] != "N/A" and
                sensor["event"]
            ):
                reading = sensor["reading"]
                for key in (
                    "lower-non-recoverable",
                    "lower-critical",
                    "lower-non-critical",
                ):
                    if sensor[key] != "N/A" and reading < sensor[key]:
                        relative = "below"
                        level = (
                            "recommended" if key == "lower-non-critical" else "critical"
                        )
                        return Alert(
                            SensorAlertClass,
                            {
                                "name": sensor["name"],
                                "relative": relative,
                                "level": level,
                                "value": reading,
                                "event": ", ".join(sensor["event"]),
                            },
                        )

                for key in (
                    "upper-non-recoverable",
                    "upper-critical",
                    "upper-non-critical",
                ):
                    if sensor[key] != "N/A" and reading > sensor[key]:
                        relative = "above"
                        level = (
                            "recommended" if key == "upper-non-critical" else "critical"
                        )
                        return Alert(
                            SensorAlertClass,
                            {
                                "name": sensor["name"],
                                "relative": relative,
                                "level": level,
                                "value": reading,
                                "event": ", ".join(sensor["event"]),
                            },
                        )
        return alerts
