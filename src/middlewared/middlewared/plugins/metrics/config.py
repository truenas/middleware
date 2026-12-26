from __future__ import annotations

from middlewared.api.current import MetricsEntry, MetricsUpdate
from middlewared.service import CallError, ConfigServicePart
import middlewared.sqlalchemy as sa


class MetricsModel(sa.Model):
    __tablename__ = "metrics"

    id = sa.Column(sa.Integer(), primary_key=True)
    keep_fine_days = sa.Column(sa.Integer(), default=7)
    keep_5m_days = sa.Column(sa.Integer(), default=30)
    keep_1h_days = sa.Column(sa.Integer(), default=1825)


class MetricsConfigServicePart(ConfigServicePart[MetricsEntry]):
    _datastore = "metrics"
    _entry = MetricsEntry

    async def do_update(self, data: MetricsUpdate) -> MetricsEntry:
        old = await self.config()
        new = old.updated(data)
        if new != old:
            await self._update(new)
            # The daemon reads its configuration only when it starts
            restart = await self.call2(self.s.service.control, "RESTART", "truenas_metrics")
            if not await restart.wait(raise_error=True):
                raise CallError("The metrics service failed to restart", CallError.ESERVICESTARTFAILURE)
        return await self.config()
