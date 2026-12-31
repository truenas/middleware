from __future__ import annotations

from collections.abc import Iterable, Mapping
from types import MappingProxyType

from truenas_pynetif.address import IFOperState

from middlewared.api.current import MetricsHistory
from middlewared.plugins.metrics.sources import Change

from .translator import GRAPHS, Line

__all__ = ("cpu_stats", "disk_stats", "interface_stats", "memory_stats", "pool_stats", "zfs_stats")

# The graph that has the same value as each part of the event
ZFS_GRAPHS = MappingProxyType(
    {
        "demand_accesses_per_second": "demandaccessespersecond",
        "demand_data_accesses_per_second": "demanddataaccessespersecond",
        "demand_metadata_accesses_per_second": "demandmetadataaccessespersecond",
        "demand_data_hits_per_second": "demanddatahitspersecond",
        "demand_data_io_hits_per_second": "demanddataiohitspersecond",
        "demand_data_misses_per_second": "demanddatamissespersecond",
        "demand_data_hit_percentage": "demanddatahitpercentage",
        "demand_data_io_hit_percentage": "demanddataiohitpercentage",
        "demand_data_miss_percentage": "demanddatamisspercentage",
        "demand_metadata_hits_per_second": "demandmetadatahitspersecond",
        "demand_metadata_io_hits_per_second": "demandmetadataiohitspersecond",
        "demand_metadata_misses_per_second": "demandmetadatamissespersecond",
        "demand_metadata_hit_percentage": "demandmetadatahitpercentage",
        "demand_metadata_io_hit_percentage": "demandmetadataiohitpercentage",
        "demand_metadata_miss_percentage": "demandmetadatamisspercentage",
        "l2arc_hits_per_second": "l2archhitspersecond",
        "l2arc_misses_per_second": "l2arcmissespersecond",
        "total_l2arc_accesses_per_second": "totall2arcaccessespersecond",
        "l2arc_access_hit_percentage": "l2architpercentage",
        "l2arc_miss_percentage": "l2arcmisspercentage",
        "bytes_read_per_second_from_the_l2arc": "l2arcbytesreadpersecond",
        "bytes_written_per_second_to_the_l2arc": "l2arcbyteswrittenpersecond",
    }
)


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


def arc_value(arc: Change, line: Line) -> float:
    """Return the current value of a line of an ARC graph, which is a rate or a share."""
    whole = arc.rate("arc", *line.fields)
    if line.kind == "rate":
        return whole
    return 100 * arc.rate("arc", line.fields[0]) / whole if whole else 0


def zfs_stats(arc: Change) -> dict[str, int]:
    return {name: round(arc_value(arc, GRAPHS[graph].lines[0])) for name, graph in ZFS_GRAPHS.items()}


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
