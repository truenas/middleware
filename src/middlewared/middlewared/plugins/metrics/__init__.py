from __future__ import annotations

import builtins
from typing import TYPE_CHECKING, Any

from truenas_pymetrics.log import RepeatLog

from middlewared.api import api_method
from middlewared.api.current import (
    MetricsCollector,
    MetricsEntry,
    MetricsHistory,
    MetricsListArgs,
    MetricsListResult,
    MetricsQuery,
    MetricsQueryArgs,
    MetricsQueryResult,
    MetricsUpdate,
    MetricsUpdateArgs,
    MetricsUpdateResult,
)
from middlewared.service import GenericConfigService, private

from .config import MetricsConfigServicePart
from .exporters import MetricsExportersService
from .gate import GateReason, QueryGate
from .history import list_collectors, query_history
from .live import MetricsLiveEventSource
from .names import EntityNames
from .system_stats import SystemStatsReader
from .system_stats import cpu_temperatures as _cpu_temperatures

if TYPE_CHECKING:
    from middlewared.main import Middleware

__all__ = ("MetricsService",)


class MetricsService(GenericConfigService[MetricsEntry]):
    class Config:
        cli_namespace = "system.metrics"
        entry = MetricsEntry
        event_sources = {
            "metrics.live": MetricsLiveEventSource,
        }
        generic = True
        role_prefix = "METRICS"

    def __init__(self, middleware: Middleware) -> None:
        super().__init__(middleware)
        self.exporters = MetricsExportersService(middleware)
        self._svc_part = MetricsConfigServicePart(self.context)
        self._gate = QueryGate(self.logger)
        self._entity_names = EntityNames(middleware)
        self._stats_log = RepeatLog(self.logger)

    @api_method(MetricsUpdateArgs, MetricsUpdateResult, check_annotations=True)
    async def do_update(self, data: MetricsUpdate) -> MetricsEntry:
        """
        Change how long the history of the system metrics is kept.

        A lower limit deletes the older samples little by little. This does not free space on the pool, but new samples
        use the space again. A higher limit does not bring deleted samples back.
        """
        return await self._svc_part.do_update(data)

    @api_method(
        MetricsListArgs,
        MetricsListResult,
        roles=["METRICS_READ"],
        cli_private=True,
        check_annotations=True,
    )
    def list(self) -> builtins.list[MetricsCollector]:
        """
        List what the system records, such as disks, network interfaces and CPUs, and the values of each sample.

        Use the names and the keys of the answer in :method:`metrics.query`.
        """
        return list_collectors(self._gate, self._entity_names)

    @api_method(
        MetricsQueryArgs,
        MetricsQueryResult,
        roles=["METRICS_READ"],
        cli_private=True,
        check_annotations=True,
    )
    def query(self, query: MetricsQuery) -> MetricsHistory:
        """
        Read the recorded history of one collector. The names and the keys come from :method:`metrics.list`.

        The answer has the values of the kernel and no rates. The points are as close together as ``points`` and the
        age of the samples allow. New samples are saved once a minute, so the newest point can be 1 minute old. The
        event ``metrics.live`` has the current values.

        For a field of the kind ``total``, the rate between two points is the difference of the values divided by the
        difference of the times. It is exact for any two points. There is no rate between two points when:

        - one of the values is ``null``
        - the second value is lower than the first one
        - a time in ``resets`` is after the first point and not after the second one

        CPU use is a share of time and not a rate. Between two points, add up the differences of ``user``, ``nice``,
        ``system``, ``irq``, ``softirq`` and ``steal``, and divide the sum by itself plus the differences of ``idle``
        and ``iowait``. ``guest`` and ``guest_nice`` are already part of ``user`` and ``nice``.

        A query for more than 500,000 values fails with a validation error. For a field of the kind ``peak``, this
        counts all samples in the time range and not only the points.

        Example:

        .. code:: json

            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "metrics.query",
                "params": [{
                    "collector": "cpu",
                    "entities": ["cpu"],
                    "fields": ["user", "system", "idle"],
                    "start": 1798000000,
                    "end": 1798003600
                }]
            }
        """
        return query_history(self._gate, self._entity_names, query)

    @private
    async def start_service(self) -> None:
        """Start the daemon at boot. On an HA system, the failover starts it on the active controller."""
        if await self.middleware.call("failover.licensed"):
            return
        await (await self.call2(self.s.service.control, "START", "truenas_metrics")).wait(raise_error=True)

    @private
    def disk_names(self) -> dict[str, str]:
        """Return the name of each disk by the key of its history."""
        return self._entity_names.disks.read()

    @private
    def cpu_temperatures(self) -> dict[str, float]:
        """Return the temperatures that the dashboard shows. ixdiagnose collects them."""
        return _cpu_temperatures()

    @private
    def system_stats(self) -> dict[str, Any]:
        """Return the current use of the CPU, the memory, the disks, the network and the pools. This takes a second.

        The heartbeat of TrueNAS Connect sends these values, so their names and types must stay."""
        reader = SystemStatsReader(self.context, self._stats_log)
        try:
            return reader.read()
        finally:
            reader.close()

    @private
    def close_queries(self, reason: GateReason) -> None:
        """Stop the queries, because the system dataset will be unmounted. They stay off until `open_queries`."""
        self._gate.close(reason)

    @private
    def open_queries(self, reason: GateReason) -> None:
        self._gate.open(reason)
