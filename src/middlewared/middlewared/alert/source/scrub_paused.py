from datetime import timedelta
import time
from typing import Any

from middlewared.alert.base import (
    Alert,
    AlertCategory,
    AlertClass,
    AlertClassConfig,
    AlertLevel,
    NonDataclassAlertClass,
    ThreadedAlertSource,
)
from middlewared.alert.schedule import IntervalSchedule
from middlewared.alert.shared_context import SharedContext


class ScrubPausedAlert(NonDataclassAlertClass[str], AlertClass):
    config = AlertClassConfig(
        category=AlertCategory.STORAGE,
        level=AlertLevel.WARNING,
        title="Scrub Is Paused",
        text="Scrub for pool %r is paused for more than 8 hours.",
    )


class ScrubPausedAlertSource(ThreadedAlertSource):
    schedule = IntervalSchedule(timedelta(minutes=5))
    run_on_backup_node = False

    def check_sync(self, shared_context: SharedContext) -> list[Alert[Any]]:
        paused_before = time.time() - self.middleware.call_sync("pool.scrub.alert_threshold") * 3600
        names = {pool["vol_name"] for pool in self.middleware.call_sync("datastore.query", "storage.volume")}
        alerts: list[Alert[Any]] = []
        for pool in shared_context.get_pools(self.middleware):
            # The boot pool and pools that are not in the database do not get this alert
            if pool["name"] not in names or pool["scan"] is None:
                continue

            pause = pool["scan"]["pause"]
            if pause is not None and pause <= paused_before:
                alerts.append(Alert(ScrubPausedAlert(pool["name"])))

        return alerts
