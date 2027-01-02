from __future__ import annotations

from middlewared.api.base import updated
from middlewared.api.current import MetricsEntry, MetricsUpdate
from middlewared.service import ConfigServicePart
import middlewared.sqlalchemy as sa

from .daemon import restart_daemon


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
        new = updated(old, data)
        if new != old:
            await self._update(new)
            await restart_daemon(self)
        return await self.config()
