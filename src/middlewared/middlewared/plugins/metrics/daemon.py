from __future__ import annotations

from typing import TYPE_CHECKING

from middlewared.service import CallError

if TYPE_CHECKING:
    from middlewared.service import ServiceContext

__all__ = ("restart_daemon",)


async def restart_daemon(context: ServiceContext) -> None:
    """Restart the metrics daemon after a change, because it reads its configuration only when it starts."""
    restart = await context.call2(context.s.service.control, "RESTART", "truenas_metrics")
    if not await restart.wait(raise_error=True):
        raise CallError("The metrics service failed to restart", CallError.ESERVICESTARTFAILURE)
