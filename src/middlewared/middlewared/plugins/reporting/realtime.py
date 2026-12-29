from __future__ import annotations

import errno
import time
import typing

from truenas_pymetrics.log import RepeatLog

from middlewared.api.current import (
    MetricsQuery,
    QueryOptions,
    ReportingRealtimeEventSourceArgs,
    ReportingRealtimeEventSourceEvent,
)
from middlewared.plugins.metrics.live import LiveEventSource
from middlewared.plugins.metrics.sources import RateReader
from middlewared.service import CallError, Service, ServiceContext, private
from middlewared.utils.zfs import query_imported_fast_impl

from .realtime_stats import cpu_stats, disk_stats, interface_stats, memory_stats, pool_stats, zfs_stats

if typing.TYPE_CHECKING:
    from middlewared.main import Middleware

__all__ = ("ReportingRealtimeService",)

# How old the usage of a pool can be, in seconds. There is a row every 5 minutes, and ZFS gives no values while the I/O
# of a pool is suspended.
POOL_AGE = 900


class RealtimeReader:
    """Reads the values of `reporting.realtime` for one caller."""

    def __init__(self, context: ServiceContext, log: RepeatLog) -> None:
        self.context = context
        self.log = log
        self.rates = RateReader(context.middleware, log, ("arc", "cpu", "cpu_temperature", "disk", "memory", "net"))

    def read(self) -> dict[str, typing.Any]:
        changes = self.rates.read()
        interfaces = self.context.call_sync2(
            self.context.s.interface.query, [], QueryOptions(extra={"retrieve_names_only": True})
        )
        return {
            "zfs": zfs_stats(changes["arc"]),
            "memory": memory_stats(changes["arc"], changes["memory"]),
            "cpu": cpu_stats(changes["cpu"], changes["cpu_temperature"]),
            "disks": disk_stats(changes["disk"]),
            "interfaces": interface_stats(changes["net"], [interface.name for interface in interfaces]),
            "pools": self.read_pools(),
        }

    def read_pools(self) -> dict[str, dict[str, int]]:
        """Return the usage of the pools from the history, because a read from ZFS can wait for the disks."""
        # The database can have rows from the future after the clock was wrong
        now = int(time.time())
        query = MetricsQuery(collector="pool_usage", fields=["used", "available"], start=now - POOL_AGE, end=now)
        try:
            history = self.context.call_sync2(self.context.s.metrics.query, query)
            names = {guid: pool["name"] for guid, pool in query_imported_fast_impl().items()}
        except CallError as error:
            if error.errno != errno.EBUSY:
                self.log.error("pools", "Cannot read the usage of the pools: %s", error)
            return {}
        except OSError:
            # A pool was exported during the read
            return {}
        return pool_stats(history, names)

    def close(self) -> None:
        self.rates.close()


class RealtimeEventSource(LiveEventSource[ReportingRealtimeEventSourceArgs]):
    """
    Retrieve real time statistics for CPU, network,
    virtual memory and zfs arc.
    """

    args = ReportingRealtimeEventSourceArgs
    event = ReportingRealtimeEventSourceEvent
    roles = ["REPORTING_READ"]

    def create_reader(self) -> RealtimeReader:
        service = self.middleware.services.reporting.realtime
        return RealtimeReader(service.context, service.log)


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

    @private
    def stats(self) -> dict[str, typing.Any]:
        """Return the values of the event `reporting.realtime`. This takes a second, because a rate needs two reads."""
        reader = RealtimeReader(self.context, self.log)
        try:
            return reader.read()
        finally:
            reader.close()
