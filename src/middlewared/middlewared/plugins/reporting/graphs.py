from __future__ import annotations

from collections.abc import Mapping, Sequence
import errno
from itertools import batched
import time
import typing

from middlewared.api.current import (
    GraphIdentifier,
    MetricsQuery,
    QueryOptions,
    ReportingGetDataResponse,
    ReportingQuery,
)
from middlewared.plugins.metrics.history import MAX_VALUES
from middlewared.plugins.metrics.names import CurrentDisks
from middlewared.service import CallError, ServiceContext, ValidationErrors
from middlewared.utils.cpu import cpu_info
from middlewared.utils.disks_.disk_class import DiskEntry
from middlewared.utils.filter_list import filter_list

from .translator import GRAPHS, UPS_GRAPHS, Graph, translate
from .utils import convert_unit

T = typing.TypeVar("T")

# The most points of a graph, which is what the web UI can show
POINTS = 3000


def to_entries(
    result: list[dict[str, typing.Any]] | dict[str, typing.Any] | int,
    model: type[T],
) -> list[T] | T | int:
    # filterable result models expect the `__query_result_item__` variant of the item model,
    # not the plain item; constructing the plain model fails serialization validation.
    constructor = typing.cast(type[T], getattr(model, "__query_result_item__", model))
    if isinstance(result, int):
        return result
    if isinstance(result, dict):
        return constructor(**result)
    return [constructor(**row) for row in result]


def disk_identifier(name: str) -> str:
    """Return the text that names a disk in the reporting API."""
    disk = DiskEntry(name=name, devpath=f"/dev/{name}")
    return f"{name} | Type: {disk.media_type} | Model: {disk.model or 'Unknown'} | Serial: {disk.serial or 'Unknown'}"


def interface_names(context: ServiceContext) -> list[str]:
    return [interface.name for interface in context.call_sync2(context.s.interface.query)]


def list_graphs(
    context: ServiceContext, disks: CurrentDisks, filters: list[typing.Any], options: QueryOptions
) -> list[dict[str, typing.Any]] | dict[str, typing.Any] | int:
    identifiers = {None: None, "disk": list(disks.read().values()), "interface": interface_names(context)}
    rows = [
        {
            "name": graph.name,
            "title": graph.title,
            "vertical_label": graph.vertical_label,
            "identifiers": identifiers[graph.identifiers],
        }
        for graph in GRAPHS.values()
    ]
    return filter_list(rows, filters, options.model_dump())


def query_range(query: ReportingQuery) -> tuple[int, int]:
    """Return the start and the end of the time range that a client asks for."""
    if query.unit:
        verrors = ValidationErrors()
        for name in ("start", "end"):
            if getattr(query, name) is not None:
                verrors.add(
                    f"reporting_query.{name}", f'{name!r} should only be used if "unit" attribute is not provided.'
                )
        verrors.check()

    end = query.end or int(time.time())
    if query.start is not None:
        return query.start, end
    return max(1, end - convert_unit(query.unit or "HOUR", query.page)), end


def thread_keys(graph: Graph) -> list[str]:
    """Return the keys for a graph of the CPU threads. The web UI removes the line of the whole CPU by its position,
    which is the first one for the use and the last one for the temperature."""
    # These are in the order of the cores
    threads = cpu_info()["logical_to_phys"]
    if graph.name == "cpu":
        return ["cpu", *(f"cpu{thread}" for thread in sorted(threads))]
    return [*(f"cpu{thread}" for thread in threads), "cpu"]


def find_keys(
    context: ServiceContext, disks: CurrentDisks, graph: Graph, wanted: Sequence[str | None] | None
) -> dict[str, list[str]]:
    """Return the keys of the entities for each wanted identifier of a graph. None stands for all identifiers."""
    if graph.identifiers == "disk":
        current = {text: [key] for key, text in disks.read().items()}
        # A name alone is not enough, because after a boot it can belong to another disk
        return current if wanted is None else {text: current[text] for text in wanted if text in current}
    if graph.identifiers == "interface":
        names = interface_names(context) if wanted is None else [name or graph.name for name in wanted]
        return {name: [name] for name in names}
    keys = [graph.key] if graph.key else thread_keys(graph)
    return {identifier or graph.name: keys for identifier in wanted or [None]}


def read_graph(
    context: ServiceContext, graph: Graph, keys: dict[str, list[str]], start: int, end: int, aggregate: bool
) -> list[ReportingGetDataResponse]:
    """Return the answer for each identifier of a graph."""
    if not keys:
        return []
    # The values of a query are limited. A graph of many threads gets fewer points, and many disks get several queries.
    size = len(graph.fields) * max(len(entities) for entities in keys.values())
    points = min(POINTS, MAX_VALUES // size)
    # The clock of a client can be wrong, and a client can give the end first
    now = int(time.time())
    first, last = sorted((min(start, now), min(end, now)))
    answers = []
    for batch in batched(keys.items(), MAX_VALUES // (size * points)):
        history = context.call_sync2(
            context.s.metrics.query,
            MetricsQuery(
                collector=graph.collector,
                entities=[key for _, entities in batch for key in entities],
                fields=graph.fields,
                start=first,
                end=last,
                points=points,
            ),
        )
        series = {entity.key: entity for entity in history.entities}
        for identifier, entities in batch:
            found = [series[key] for key in entities]
            answers.append(translate(graph, identifier, start, end, aggregate, history.ts, found))
    return answers


def get_data(
    context: ServiceContext,
    disks: CurrentDisks,
    wanted: Mapping[str, Sequence[str | None] | None],
    query: ReportingQuery,
) -> list[ReportingGetDataResponse]:
    """Return the answers for the wanted identifiers of each graph. None stands for all identifiers."""
    start, end = query_range(query)
    for name in wanted:
        if name not in GRAPHS and name not in UPS_GRAPHS:
            raise CallError(f"{name!r} is not a valid graph plugin.", errno.ENOENT)

    answers = []
    try:
        for name, identifiers in wanted.items():
            if name in UPS_GRAPHS:
                for identifier in identifiers or [None]:
                    answers.append(translate(UPS_GRAPHS[name], identifier or name, start, end, query.aggregate, [], []))
            else:
                keys = find_keys(context, disks, GRAPHS[name], identifiers)
                answers += read_graph(context, GRAPHS[name], keys, start, end, query.aggregate)
    except CallError as error:
        # The clients of this API expect no error when the history is not available, for example during a failover
        if error.errno != errno.EBUSY:
            context.logger.warning("Cannot read the metrics: %s", error)
        return []
    return answers


def wanted_graphs(graphs: list[GraphIdentifier]) -> dict[str, list[str | None]]:
    """Return the wanted identifiers of each graph."""
    wanted: dict[str, list[str | None]] = {}
    for graph in graphs:
        wanted.setdefault(graph.name, []).append(graph.identifier)
    return wanted
