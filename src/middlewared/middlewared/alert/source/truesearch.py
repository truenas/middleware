from datetime import timedelta

from middlewared.alert.base import Alert, AlertCategory, AlertClass, AlertLevel, AlertSource
from middlewared.alert.schedule import IntervalSchedule


class TruesearchUnavailableAlertClass(AlertClass):
    category = AlertCategory.SHARING
    level = AlertLevel.WARNING
    title = "TrueSearch cannot run"
    text = (
        "Share search does not work because TrueSearch cannot run. %(reasons)s Fix the cause or turn off SMB "
        "Spotlight search and Webshare search."
    )


class TruesearchUnavailableAlertSource(AlertSource):
    schedule = IntervalSchedule(timedelta(hours=1))
    run_on_backup_node = False

    async def check(self) -> Alert | None:
        if not (reasons := await self.call2(self.s.truesearch.unavailable_reasons)):
            return None

        if not await self.call2(self.s.truesearch.wanted):
            return None

        return Alert(TruesearchUnavailableAlertClass, {"reasons": " ".join(reasons)})
