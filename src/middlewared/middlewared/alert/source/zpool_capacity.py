from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from middlewared.alert.base import (
    Alert,
    AlertCategory,
    AlertClass,
    AlertClassConfig,
    AlertLevel,
    AlertSource,
)
from middlewared.alert.schedule import IntervalSchedule


@dataclass(kw_only=True)
class ZpoolCapacityNoticeAlert(AlertClass):
    config = AlertClassConfig(
        category=AlertCategory.STORAGE,
        level=AlertLevel.NOTICE,
        title="Pool Space Usage Is Above 85%",
        text="Space usage for pool '%(volume)s' is %(capacity)d%%.",
        proactive_support=True,
    )

    volume: str
    capacity: int

    @classmethod
    def key_from_args(cls, args: Any) -> Any:
        return [args['volume']]


@dataclass(kw_only=True)
class ZpoolCapacityWarningAlert(AlertClass):
    config = AlertClassConfig(
        category=AlertCategory.STORAGE,
        level=AlertLevel.WARNING,
        title="Pool Space Usage Is Above 90%",
        text="Space usage for pool '%(volume)s' is %(capacity)d%%.",
        proactive_support=True,
    )

    volume: str
    capacity: int

    @classmethod
    def key_from_args(cls, args: Any) -> Any:
        return [args['volume']]


@dataclass(kw_only=True)
class ZpoolCapacityCriticalAlert(AlertClass):
    config = AlertClassConfig(
        category=AlertCategory.STORAGE,
        level=AlertLevel.CRITICAL,
        title="Pool Space Usage Is Above 95%",
        text="Space usage for pool '%(volume)s' is %(capacity)d%%.",
        proactive_support=True,
    )

    volume: str
    capacity: int

    @classmethod
    def key_from_args(cls, args: Any) -> Any:
        return [args['volume']]


class ZpoolCapacityAlertSource(AlertSource):
    schedule = IntervalSchedule(timedelta(minutes=5))

    async def check(self) -> list[Alert[Any]] | Alert[Any] | None:
        return await self.reconcile([])

    async def reconcile(self, current_alerts: list[Alert[Any]]) -> list[Alert[Any]] | Alert[Any] | None:
        thresholds = [
            (95, ZpoolCapacityCriticalAlert),
            (90, ZpoolCapacityWarningAlert),
            (85, ZpoolCapacityNoticeAlert),
        ]
        # The threshold of each pool's current alert.
        previous = {
            alert.instance.args()["volume"]: target_capacity
            for alert in current_alerts
            for target_capacity, klass in thresholds
            if isinstance(alert.instance, klass)
        }
        alerts: list[Alert[Any]] = []
        # query_impl with pool_names=None skips boot pools, so we query
        # the boot pool explicitly to ensure capacity alerts still fire.
        pools = await self.middleware.call("zpool.query_impl", {"properties": ["capacity"]})
        boot_pool = await self.middleware.call2(self.middleware.services.boot.pool_name)
        pools.extend(await self.middleware.call(
            "zpool.query_impl",
            {"pool_names": [boot_pool], "properties": ["capacity"]}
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
                            klass(volume=pool["name"], capacity=capacity),
                        )
                    )
                    break

        return alerts
