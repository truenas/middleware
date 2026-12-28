from __future__ import annotations

import threading
import time

from truenas_pymetrics.collectors import COLLECTORS, CollectorSpec
from truenas_pymetrics.disks import DiskKeys
from truenas_pymetrics.store import QueryTooLargeError

from middlewared.api.current import (
    MetricsCollector,
    MetricsEntity,
    MetricsField,
    MetricsHistory,
    MetricsQuery,
    MetricsSeries,
)
from middlewared.service import ValidationErrors

from .collectors import find_collector
from .gate import QueryGate

__all__ = ("DiskNames", "list_collectors", "query_history")

# The most values that one query can have
MAX_VALUES = 500_000
# The collectors whose entities are disks
DISK_COLLECTORS = ("disk", "disk_temperature")
# How often the identities of the disks are read, in seconds. The daemon also commits a new disk only once a minute.
DISK_REFRESH = 60.0
# How long to wait for the identities of disks without a unique serial, in seconds
DISK_WAIT = 1.0


class DiskNames:
    """The current name of each disk by the key of its history.

    The names in the database are the ones of the last sample. After a boot, another disk can have such a name."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.disks = DiskKeys()
        self.refresh_at = 0.0

    def current(self) -> dict[str, str]:
        with self.lock:
            if time.monotonic() >= self.refresh_at:
                self.disks.refresh()
                self.disks.wait(DISK_WAIT)
                self.refresh_at = time.monotonic() + DISK_REFRESH
            return {key: name for name, key in self.disks.current().items()}


def current_name(collector: CollectorSpec, key: str, stored: str | None, disks: dict[str, str]) -> str | None:
    return disks.get(key) if collector.name in DISK_COLLECTORS else stored


def collector_fields(collector: CollectorSpec) -> list[MetricsField]:
    return [
        MetricsField(name=field.name, kind=field.kind, unit=field.unit, description=field.description)
        for field in collector.fields
    ] + [
        MetricsField(name=peak.name, kind="peak", unit=peak.unit, description=peak.description)
        for peak in collector.peaks
    ]


def list_collectors(gate: QueryGate, disk_names: DiskNames) -> list[MetricsCollector]:
    disks = disk_names.current()
    with gate.reader() as reader:
        entities = {collector.name: reader.entities(collector.name) for collector in COLLECTORS}
    return [
        MetricsCollector(
            name=collector.name,
            interval=collector.interval,
            entities=[
                MetricsEntity(key=entity.key, name=current_name(collector, entity.key, entity.name, disks))
                for entity in entities[collector.name]
            ],
            fields=collector_fields(collector),
        )
        for collector in COLLECTORS
    ]


def query_history(gate: QueryGate, disk_names: DiskNames, query: MetricsQuery) -> MetricsHistory:
    verrors = ValidationErrors()
    collector = find_collector(verrors, "query.", query.collector, query.fields, peaks=True)
    if query.end < query.start:
        verrors.add("query.end", "The end is before the start")
    verrors.check()
    assert collector is not None

    disks = disk_names.current() if collector.name in DISK_COLLECTORS else {}
    try:
        with gate.reader() as reader:
            result = reader.query(
                collector,
                query.fields,
                query.start,
                query.end,
                query.points,
                keys=query.entities,
                max_values=MAX_VALUES,
            )
    except QueryTooLargeError as error:
        verrors.add("query", f"{error}. Ask for fewer points, entities or fields.")
        raise verrors
    return MetricsHistory(
        step=result.step,
        ts=result.ts,
        entities=[
            MetricsSeries(
                key=series.key,
                name=current_name(collector, series.key, series.name, disks),
                fields=series.fields,
                resets=series.resets,
            )
            for series in result.entities
        ],
        failovers=result.failovers,
    )
