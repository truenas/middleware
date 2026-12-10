from datetime import timedelta

from middlewared.alert.base import (
    AlertClass,
    AlertCategory,
    AlertLevel,
    Alert,
    AlertSource,
)
from middlewared.alert.schedule import IntervalSchedule


class ZpoolCapacityNoticeAlertClass(AlertClass):
    category = AlertCategory.STORAGE
    level = AlertLevel.NOTICE
    title = "Pool Space Usage Is Above 85%"
    text = "Space usage for pool '%(volume)s' is %(capacity)d%%."
    proactive_support = True


class ZpoolCapacityWarningAlertClass(AlertClass):
    category = AlertCategory.STORAGE
    level = AlertLevel.WARNING
    title = "Pool Space Usage Is Above 90%"
    text = "Space usage for pool '%(volume)s' is %(capacity)d%%."
    proactive_support = True


class ZpoolCapacityCriticalAlertClass(AlertClass):
    category = AlertCategory.STORAGE
    level = AlertLevel.CRITICAL
    title = "Pool Space Usage Is Above 95%"
    text = "Space usage for pool '%(volume)s' is %(capacity)d%%."
    proactive_support = True


class ZpoolCapacityAlertSource(AlertSource):
    schedule = IntervalSchedule(timedelta(minutes=5))

    async def reconcile(self, current_alerts):
        thresholds = (
            (95, ZpoolCapacityCriticalAlertClass),
            (90, ZpoolCapacityWarningAlertClass),
            (85, ZpoolCapacityNoticeAlertClass),
        )
        # The threshold of each pool's current alert.
        previous = {
            alert.args["volume"]: target_capacity
            for alert in current_alerts
            for target_capacity, klass in thresholds
            if alert.klass is klass
        }
        alerts = []
        # query_impl with pool_names=None skips boot pools, so we query
        # the boot pool explicitly to ensure capacity alerts still fire.
        pools = await self.middleware.call("zpool.query_impl", {"properties": ["capacity"]})
        pools.extend(await self.middleware.call(
            "zpool.query_impl",
            {"pool_names": [await self.middleware.call("boot.pool_name")], "properties": ["capacity"]}
        ))
        for pool in pools:
            try:
                capacity = int(pool["properties"]["capacity"]["value"])
            except (KeyError, ValueError):
                continue

            for target_capacity, klass in thresholds:
                # One point below a threshold, keep its alert if the pool's current alert is at that threshold or
                # higher, so that capacity oscillating around the threshold does not flap it.
                if capacity >= target_capacity or (
                    capacity == target_capacity - 1 and previous.get(pool["name"], 0) >= target_capacity
                ):
                    alerts.append(
                        Alert(
                            klass,
                            {
                                "volume": pool["name"],
                                "capacity": capacity,
                            },
                            key=[pool["name"]],
                        )
                    )
                    break

        return alerts
