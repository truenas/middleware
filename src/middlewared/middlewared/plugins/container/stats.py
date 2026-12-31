from __future__ import annotations

from typing import TYPE_CHECKING

from truenas_pymetrics.log import RepeatLog

from middlewared.api.current import ContainersMetricsEventSourceArgs, ContainersMetricsEventSourceEvent
from middlewared.plugins.metrics.live import LiveEventSource
from middlewared.plugins.metrics.sources import Change, RateReader
from middlewared.service import Service

if TYPE_CHECKING:
    from middlewared.main import Middleware

KIB = 1024
MIB = 1024 * 1024


def container_stats(change: Change, key: str) -> dict[str, dict[str, float]]:
    memory, files, shared = (
        change.value(key, name) or 0 for name in ('memory_current', 'memory_file', 'memory_shmem')
    )
    return {
        'cpu': {
            # These are microseconds per second, and a thread that is always busy has 100 percent
            'cpu_user_percentage': round(change.rate(key, 'cpu_user_usec') / 10_000, 3),
            'cpu_system_percentage': round(change.rate(key, 'cpu_system_usec') / 10_000, 3),
        },
        'mem_usage': {
            # The kernel can free the cache of files at any time, but not a tmpfs, which it counts as files too
            'mem_usage_ram_mib': round(max(0, memory - files + shared) / MIB, 3),
            # TrueNAS has no swap
            'mem_usage_swap_mib': 0,
        },
        'io': {
            'io_read_kib_s': round(change.rate(key, 'dataset_rd_bytes') / KIB, 3),
            'io_write_kib_s': round(change.rate(key, 'dataset_wr_bytes') / KIB, 3),
        },
        'serviced_ops': {
            'serviced_ops_read_operations_s': round(change.rate(key, 'dataset_rd_ios'), 3),
            'serviced_ops_write_operations_s': round(change.rate(key, 'dataset_wr_ios'), 3),
        },
        'pids_current': {'pids_current_pids_pids': change.value(key, 'threads') or 0},
        'io_full_pressure': {
            'io_full_pressure_full_60_percentage': (change.value(key, 'io_pressure_full_avg60') or 0) / 100,
        },
    }


class ContainerStatsReader:
    """Reads the events of `container.metrics` for one subscription."""

    def __init__(self, middleware: Middleware) -> None:
        self.middleware = middleware
        self.rates = RateReader(middleware, RepeatLog(middleware.logger), ('container',))

    def read(self) -> dict[str, dict[str, dict[str, float]]] | None:
        change = self.rates.read()['container']
        containers = self.middleware.call_sync('datastore.query', 'container.container')
        ids = {container['uuid']: str(container['id']) for container in containers}
        if not ids:
            return None
        # A container that has just started has no rates yet
        return {
            ids[key]: container_stats(change, key) for key in change.keys() if key in ids and change.has_rates(key)
        }

    def close(self) -> None:
        self.rates.close()


class ContainersMetricsEventSource(LiveEventSource[ContainersMetricsEventSourceArgs]):
    """
    The current use of CPU time, memory and storage by each container.

    Replaced by ``metrics.live``, which has the values of the kernel in the collector ``container``.
    """

    args = ContainersMetricsEventSourceArgs
    event = ContainersMetricsEventSourceEvent
    roles = ['CONTAINER_READ']
    removed_in = 'v29'

    def create_reader(self) -> ContainerStatsReader:
        return ContainerStatsReader(self.middleware)


class ContainersService(Service):

    class Config:
        cli_namespace = 'service.container'
        event_sources = {
            'container.metrics': ContainersMetricsEventSource,
        }
