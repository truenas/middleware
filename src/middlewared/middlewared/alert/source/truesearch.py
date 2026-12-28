from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from middlewared.alert.base import Alert, AlertCategory, AlertClass, AlertClassConfig, AlertLevel, AlertSource
from middlewared.alert.schedule import IntervalSchedule
from middlewared.alert.shared_context import SharedContext


@dataclass(kw_only=True)
class TruesearchUnavailableAlert(AlertClass):
    config = AlertClassConfig(
        category=AlertCategory.SHARING,
        level=AlertLevel.WARNING,
        title="TrueSearch cannot run",
        text=(
            "Share search does not work because TrueSearch cannot run. %(reasons)s Fix the cause or turn off SMB "
            "Spotlight search and Webshare search."
        ),
    )

    reasons: str


class TruesearchUnavailableAlertSource(AlertSource):
    schedule = IntervalSchedule(timedelta(hours=1))
    run_on_backup_node = False

    async def check(self, shared_context: SharedContext) -> Alert[Any] | None:
        if not (reasons := await self.call2(self.s.truesearch.unavailable_reasons)):
            return None

        if not await self.call2(self.s.truesearch.wanted):
            return None

        return Alert(TruesearchUnavailableAlert(reasons=" ".join(reasons)))
