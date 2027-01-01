from __future__ import annotations

from middlewared.api.base import updated
from middlewared.api.current import MetricsEntry, MetricsUpdate, ReportingEntry, ReportingUpdate
from middlewared.service import ConfigServicePart

# The lowest and the highest limit that `metrics.update` allows, in days
FINE_DAYS = 1, 30
FIVE_MINUTE_DAYS = 7, 365
# Seconds between two samples of the second limit
TIER1_INTERVAL = 300


def nearest(days: int, limits: tuple[int, int]) -> int:
    lowest, highest = limits
    return min(max(days, lowest), highest)


def to_entry(limits: MetricsEntry) -> ReportingEntry:
    return ReportingEntry(
        id=limits.id,
        tier0_days=limits.keep_fine_days,
        tier1_days=limits.keep_5m_days,
        tier1_update_interval=TIER1_INTERVAL,
    )


class ReportingConfigServicePart(ConfigServicePart[ReportingEntry]):
    """The limits of `metrics.config` with the names of this API."""

    _entry = ReportingEntry

    async def config(self) -> ReportingEntry:
        return to_entry(await self.call2(self.s.metrics.config))

    async def do_update(self, data: ReportingUpdate) -> ReportingEntry:
        new = updated(await self.config(), data)
        limits = await self.call2(
            self.s.metrics.update,
            MetricsUpdate(
                keep_fine_days=nearest(new.tier0_days, FINE_DAYS),
                keep_5m_days=nearest(new.tier1_days, FIVE_MINUTE_DAYS),
            ),
        )
        return to_entry(limits)
