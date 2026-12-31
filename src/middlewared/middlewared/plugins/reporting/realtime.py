from __future__ import annotations

import typing

from truenas_pymetrics.log import RepeatLog

from middlewared.api.current import ReportingRealtimeEventSourceArgs, ReportingRealtimeEventSourceEvent
from middlewared.plugins.metrics.live import LiveEventSource
from middlewared.plugins.metrics.system_stats import SystemStatsReader
from middlewared.service import Service

if typing.TYPE_CHECKING:
    from middlewared.main import Middleware

__all__ = ("ReportingRealtimeService",)


class RealtimeEventSource(LiveEventSource[ReportingRealtimeEventSourceArgs]):
    """
    Retrieve real time statistics for CPU, network,
    virtual memory and zfs arc.

    Replaced by ``metrics.live``, which has the values of the kernel for each collector. The usage of the pools is in
    ``metrics.query``.
    """

    args = ReportingRealtimeEventSourceArgs
    event = ReportingRealtimeEventSourceEvent
    roles = ["REPORTING_READ"]
    removed_in = "v29"

    def create_reader(self) -> SystemStatsReader:
        service = self.middleware.services.reporting.realtime
        return SystemStatsReader(service.context, service.log)


class ReportingRealtimeService(Service):
    class Config:
        namespace = "reporting.realtime"
        cli_private = True
        event_sources = {
            "reporting.realtime": RealtimeEventSource,
        }

    def __init__(self, middleware: Middleware) -> None:
        super().__init__(middleware)
        self.log = RepeatLog(self.logger)
