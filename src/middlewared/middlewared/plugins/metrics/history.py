from __future__ import annotations

from truenas_pymetrics.collectors import COLLECTORS, CollectorSpec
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
from .names import EntityNames

__all__ = ("list_collectors", "query_history")

# The most values that one query can have
MAX_VALUES = 500_000


def current_name(names: dict[str, str] | None, key: str, stored: str | None) -> str | None:
    return stored if names is None else names.get(key)


def collector_fields(collector: CollectorSpec) -> list[MetricsField]:
    return [
        MetricsField(name=field.name, kind=field.kind, unit=field.unit, description=field.description)
        for field in collector.fields
    ] + [
        MetricsField(name=peak.name, kind="peak", unit=peak.unit, description=peak.description)
        for peak in collector.peaks
    ]


def list_collectors(gate: QueryGate, entity_names: EntityNames) -> list[MetricsCollector]:
    names = {collector.name: entity_names.current(collector.name) for collector in COLLECTORS}
    with gate.reader() as reader:
        entities = {collector.name: reader.entities(collector.name) for collector in COLLECTORS}
    return [
        MetricsCollector(
            name=collector.name,
            interval=collector.interval,
            entities=[
                MetricsEntity(key=entity.key, name=current_name(names[collector.name], entity.key, entity.name))
                for entity in entities[collector.name]
            ],
            fields=collector_fields(collector),
        )
        for collector in COLLECTORS
    ]


def query_history(gate: QueryGate, entity_names: EntityNames, query: MetricsQuery) -> MetricsHistory:
    verrors = ValidationErrors()
    collector = find_collector(verrors, "query.", query.collector, query.fields, peaks=True)
    if query.end < query.start:
        verrors.add("query.end", "The end is before the start")
    verrors.check()
    assert collector is not None

    names = entity_names.current(collector.name)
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
                name=current_name(names, series.key, series.name),
                fields=series.fields,
                resets=series.resets,
            )
            for series in result.entities
        ],
        failovers=result.failovers,
    )
