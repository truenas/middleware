from datetime import time
from typing import Any

from middlewared.api.base import updated
from middlewared.api.current import PoolResilverEntry, PoolResilverUpdate
from middlewared.service import ConfigServicePart, ValidationErrors
import middlewared.sqlalchemy as sa


class PoolResilverModel(sa.Model):
    __tablename__ = "storage_resilver"

    id = sa.Column(sa.Integer(), primary_key=True)
    enabled = sa.Column(sa.Boolean(), default=True)
    begin = sa.Column(sa.Time(), default=time(hour=18))
    end = sa.Column(sa.Time(), default=time(hour=9))
    weekday = sa.Column(sa.String(120), default="1,2,3,4,5,6,7")


class PoolResilverConfigServicePart(ConfigServicePart[PoolResilverEntry]):
    _datastore = "storage.resilver"
    _entry = PoolResilverEntry

    async def extend(self, data: dict[str, Any]) -> dict[str, Any]:
        data["begin"] = data["begin"].strftime("%H:%M")
        data["end"] = data["end"].strftime("%H:%M")
        data["weekday"] = [int(v) for v in data["weekday"].split(",") if v]
        return data

    async def do_update(self, data: PoolResilverUpdate) -> PoolResilverEntry:
        old = await self.config()
        new = updated(old, data)
        verrors = ValidationErrors()
        if not new.weekday:
            verrors.add("pool_resilver_update.weekday", "At least one weekday should be selected")
        verrors.check()

        if new != old:
            await self.middleware.call(
                "datastore.update",
                self._datastore,
                new.id,
                {
                    "enabled": new.enabled,
                    "begin": new.begin,
                    "end": new.end,
                    "weekday": ",".join(str(day) for day in new.weekday),
                },
            )
            await (await self.call2(self.s.service.control, "RESTART", "cron")).wait(raise_error=True)
            await self.call2(self.s.pool.resilver.configure_priority)

        return await self.config()
