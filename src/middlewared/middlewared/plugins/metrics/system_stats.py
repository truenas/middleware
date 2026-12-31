from __future__ import annotations

from collections.abc import Iterable, Mapping
import errno
import time
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

from truenas_pymetrics.collectors import Options
from truenas_pymetrics.log import RepeatLog
from truenas_pynetif.address import IFOperState

from middlewared.api.current import MetricsHistory, MetricsQuery, QueryOptions
from middlewared.service import CallError
from middlewared.utils.zfs import query_imported_fast_impl

from .sources import Change, LiveReader, RateReader

if TYPE_CHECKING:
    from middlewared.service import ServiceContext

__all__ = ("SystemStatsReader", "cpu_temperatures")

# How old the usage of a pool can be, in seconds. There is a row every 5 minutes, and ZFS gives no values while the I/O
# of a pool is suspended.
POOL_AGE = 900

DEMAND_DATA = ("demand_data_hits", "demand_data_iohits", "demand_data_misses")
DEMAND_METADATA = ("demand_metadata_hits", "demand_metadata_iohits", "demand_metadata_misses")
L2ARC = ("l2_hits", "l2_misses")

# The rate of the sum of some fields, or the share of one field in this sum in percent. TrueNAS Connect and the clients
# of `reporting.realtime` know the names.
ARC_STATS: Mapping[str, tuple[str | None, tuple[str, ...]]] = MappingProxyType(
    {
        "demand_accesses_per_second": (None, (*DEMAND_DATA, *DEMAND_METADATA)),
        "demand_data_accesses_per_second": (None, DEMAND_DATA),
        "demand_metadata_accesses_per_second": (None, DEMAND_METADATA),
        "demand_data_hits_per_second": (None, ("demand_data_hits",)),
        "demand_data_io_hits_per_second": (None, ("demand_data_iohits",)),
        "demand_data_misses_per_second": (None, ("demand_data_misses",)),
        "demand_data_hit_percentage": ("demand_data_hits", DEMAND_DATA),
        "demand_data_io_hit_percentage": ("demand_data_iohits", DEMAND_DATA),
        "demand_data_miss_percentage": ("demand_data_misses", DEMAND_DATA),
        "demand_metadata_hits_per_second": (None, ("demand_metadata_hits",)),
        "demand_metadata_io_hits_per_second": (None, ("demand_metadata_iohits",)),
        "demand_metadata_misses_per_second": (None, ("demand_metadata_misses",)),
        "demand_metadata_hit_percentage": ("demand_metadata_hits", DEMAND_METADATA),
        "demand_metadata_io_hit_percentage": ("demand_metadata_iohits", DEMAND_METADATA),
        "demand_metadata_miss_percentage": ("demand_metadata_misses", DEMAND_METADATA),
        "l2arc_hits_per_second": (None, ("l2_hits",)),
        "l2arc_misses_per_second": (None, ("l2_misses",)),
        "total_l2arc_accesses_per_second": (None, L2ARC),
        "l2arc_access_hit_percentage": ("l2_hits", L2ARC),
        "l2arc_miss_percentage": ("l2_misses", L2ARC),
        "bytes_read_per_second_from_the_l2arc": (None, ("l2_read_bytes",)),
        "bytes_written_per_second_to_the_l2arc": (None, ("l2_write_bytes",)),
    }
)


def cpu_temperatures() -> dict[str, float]:
    """Return the temperature of each CPU thread and of the whole CPU. A virtual machine has none."""
    reader = LiveReader("cpu_temperature", Options())
    try:
        samples = reader.read().samples
    finally:
        reader.close()
    return {key: value / 1000 for key, sample in samples.items() if (value := sample.values[0]) is not None}


def cpu_stats(cpu: Change, temperature: Change) -> dict[str, dict[str, float | None]]:
    """Return the use in percent and the temperature in degrees Celsius of each thread and of the whole CPU."""
    result = {}
    for key in cpu.keys():
        degrees = temperature.value(key, "temperature")
        result[key] = {
            "usage": cpu.busy_percent(key),
            "temp": None if degrees is None else round(degrees / 1000, 1),
        }
    return result


def memory_stats(arc: Change, memory: Change) -> dict[str, int]:
    return {
        "arc_size": arc.value("arc", "size") or 0,
        "arc_free_memory": arc.value("arc", "memory_free_bytes") or 0,
        # This is negative when the ARC must give memory back
        "arc_available_memory": max(0, arc.value("arc", "memory_available_bytes") or 0),
        "physical_memory_total": memory.value("memory", "mem_total") or 0,
        "physical_memory_available": memory.value("memory", "mem_available") or 0,
    }


def arc_value(arc: Change, part: str | None, fields: tuple[str, ...]) -> float:
    whole = arc.rate("arc", *fields)
    if part is None:
        return whole
    return 100 * arc.rate("arc", part) / whole if whole else 0


def zfs_stats(arc: Change) -> dict[str, int]:
    return {name: round(arc_value(arc, part, fields)) for name, (part, fields) in ARC_STATS.items()}


def disk_stats(disk: Change) -> dict[str, float]:
    """Return the sum of all disks. `busy` is their average in milliseconds per second."""
    keys = disk.keys()
    busy = sum(disk.rate(key, "busy_ms") for key in keys)
    return {
        "read_ops": round(sum(disk.rate(key, "rd_ios") for key in keys)),
        "read_bytes": round(sum(disk.rate(key, "rd_bytes") for key in keys)),
        "write_ops": round(sum(disk.rate(key, "wr_ios") for key in keys)),
        "write_bytes": round(sum(disk.rate(key, "wr_bytes") for key in keys)),
        "busy": round(busy / len(keys), 3) if keys else 0,
    }


def interface_stats(net: Change, names: Iterable[str]) -> dict[str, dict[str, str | int]]:
    result: dict[str, dict[str, str | int]] = {}
    for name in names:
        if net.value(name, "operstate") == IFOperState.UP:
            result[name] = {
                "link_state": "LINK_STATE_UP",
                "speed": net.value(name, "speed") or 0,
                "received_bytes_rate": round(net.rate(name, "rx_bytes")),
                "sent_bytes_rate": round(net.rate(name, "tx_bytes")),
            }
        else:
            result[name] = {
                "link_state": "LINK_STATE_DOWN",
                "speed": 0,
                "received_bytes": 0,
                "sent_bytes": 0,
                "received_bytes_rate": 0,
                "sent_bytes_rate": 0,
            }
    return result


def pool_stats(history: MetricsHistory, names: Mapping[str, str]) -> dict[str, dict[str, int]]:
    """Return the newest usage of each pool. names has the name of each imported pool by its GUID."""
    result = {}
    for series in history.entities:
        rows = zip(series.fields["used"], series.fields["available"], strict=True)
        known = [(used, available) for used, available in rows if used is not None and available is not None]
        if known and series.key in names:
            used, available = known[-1]
            result[names[series.key]] = {"available": available, "used": used, "total": used + available}
    return result


class SystemStatsReader:
    """Reads the current use of the system for one caller. The first read takes a second, because a rate needs two."""

    def __init__(self, context: ServiceContext, log: RepeatLog) -> None:
        self.context = context
        self.log = log
        self.rates = RateReader(context.middleware, log, ("arc", "cpu", "cpu_temperature", "disk", "memory", "net"))

    def read(self) -> dict[str, Any]:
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
