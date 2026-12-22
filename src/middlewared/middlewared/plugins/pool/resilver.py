from __future__ import annotations

from typing import TYPE_CHECKING

from middlewared.api import api_method
from middlewared.api.current import (
    PoolResilverEntry,
    PoolResilverUpdate,
    PoolResilverUpdateArgs,
    PoolResilverUpdateResult,
)
from middlewared.service import GenericConfigService, private

from .resilver_config import PoolResilverConfigServicePart
from .resilver_priority import configure_priority

if TYPE_CHECKING:
    from middlewared.main import Middleware

__all__ = ("PoolResilverService",)


class PoolResilverService(GenericConfigService[PoolResilverEntry]):
    class Config:
        namespace = "pool.resilver"
        cli_namespace = "storage.resilver"
        entry = PoolResilverEntry
        generic = True
        role_prefix = "POOL"

    def __init__(self, middleware: Middleware) -> None:
        super().__init__(middleware)
        self._svc_part = PoolResilverConfigServicePart(self.context)

    @api_method(PoolResilverUpdateArgs, PoolResilverUpdateResult, roles=["POOL_WRITE"], check_annotations=True)
    async def do_update(self, data: PoolResilverUpdate) -> PoolResilverEntry:
        """
        Configure Pool Resilver Priority.

        If ``begin`` time is greater than ``end`` time it means it will rollover the day, e.g.
        begin = "19:00", end = "05:00" will increase pool resilver priority from 19:00 of one day
        until 05:00 of the next day.

        ``weekday`` follows crontab(5) values 0-7 (0 or 7 is Sun).

        Enable pool resilver priority all business days from 7PM to 5AM::

            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "pool.resilver.update",
                "params": [{
                    "enabled": true,
                    "begin": "19:00",
                    "end": "05:00",
                    "weekday": [1, 2, 3, 4, 5]
                }]
            }
        """
        return await self._svc_part.do_update(data)

    @private
    def configure_priority(self) -> None:
        configure_priority(self.context)


async def setup(middleware: Middleware) -> None:
    middleware.create_task(middleware.call2(middleware.services.pool.resilver.configure_priority))
