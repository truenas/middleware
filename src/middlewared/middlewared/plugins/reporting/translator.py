from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from statistics import fmean
from types import MappingProxyType
from typing import Any, Literal

from truenas_pymetrics.rates import busy_shares, gauges, rates

from middlewared.api.base import validate
from middlewared.api.current import MetricsSeries, ReportingGetDataResponse

__all__ = ("GRAPHS", "Graph", "Line", "translate")

# The fields that busy_shares needs, in its order
CPU_TIMES = ("user", "nice", "system", "idle", "iowait", "irq", "softirq", "steal")
DEMAND_DATA = ("demand_data_hits", "demand_data_iohits", "demand_data_misses")
DEMAND_METADATA = ("demand_metadata_hits", "demand_metadata_iohits", "demand_metadata_misses")


@dataclass(frozen=True, slots=True, kw_only=True)
class Line:
    """A line of a graph. Its values come from the fields of one entity, and a line without a name has the key of it.

    - gauge is the value of the field.
    - rate is the rate of the sum of the fields.
    - share is the rate of the first field in percent of the rate of the sum.
    - busy is the busy share of a CPU in thousandths.

    A line with an identifier is only in the answer for this identifier."""

    name: str = ""
    kind: Literal["gauge", "rate", "share", "busy"]
    fields: tuple[str, ...]
    scale: float = 1
    identifier: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class Graph:
    """A graph of the reporting API. It has one answer for each identifier, or only one when it has none.

    Without a key, a graph has a line for each CPU thread."""

    name: str
    title: str
    vertical_label: str
    collector: str
    lines: tuple[Line, ...]
    key: str | None = None
    identifiers: Literal["disk", "interface"] | None = None
    # A 0 is a missing value and not part of the aggregations. No sensor gives 0 degrees.
    skip_zeros: bool = False

    @property
    def fields(self) -> list[str]:
        return list(dict.fromkeys(field for line in self.lines for field in line.fields))

    @property
    def line_identifiers(self) -> list[str]:
        return [line.identifier for line in self.lines if line.identifier is not None]


def arc_graph(
    name: str,
    title: str,
    vertical_label: str,
    legend: str,
    kind: Literal["gauge", "rate", "share"],
    fields: tuple[str, ...],
) -> Graph:
    line = Line(name=legend, kind=kind, fields=fields)
    return Graph(name=name, title=title, vertical_label=vertical_label, collector="arc", key="arc", lines=(line,))


def ups_graph(name: str, title: str, vertical_label: str, *lines: Line) -> Graph:
    return Graph(
        name=name, title=title, vertical_label=vertical_label, collector="ups", key="ups", lines=lines, skip_zeros=True
    )


def ups_line(legend: str, field: str, scale: float = 0.001, identifier: str | None = None) -> Line:
    return Line(name=legend, kind="gauge", fields=(field,), scale=scale, identifier=identifier)


def part_first(fields: tuple[str, ...], index: int) -> tuple[str, ...]:
    """Return the fields of a share, which begin with the field that it is about."""
    return fields[index], *fields[:index], *fields[index + 1 :]


# The clients know the names, the titles and the legends, and the web UI finds some lines by their position
GRAPHS = MappingProxyType(
    {
        graph.name: graph
        for graph in (
            Graph(
                name="cpu",
                title="CPU Usage",
                vertical_label="%CPU",
                collector="cpu",
                lines=(Line(kind="busy", fields=CPU_TIMES, scale=0.1),),
            ),
            Graph(
                name="cputemp",
                title="CPU Temperature",
                vertical_label="Celsius",
                collector="cpu_temperature",
                lines=(Line(kind="gauge", fields=("temperature",), scale=0.001),),
                skip_zeros=True,
            ),
            Graph(
                name="memory",
                title="Physical memory available",
                vertical_label="Bytes",
                collector="memory",
                key="memory",
                lines=(Line(name="available", kind="gauge", fields=("mem_available",)),),
            ),
            Graph(
                name="disk",
                title="Disk I/O ({identifier})",
                vertical_label="Kibibytes/s",
                collector="disk",
                identifiers="disk",
                lines=(
                    Line(name="reads", kind="rate", fields=("rd_bytes",), scale=1 / 1024),
                    Line(name="writes", kind="rate", fields=("wr_bytes",), scale=1 / 1024),
                ),
            ),
            Graph(
                name="interface",
                title="Interface Traffic ({identifier})",
                vertical_label="Kilobits/s",
                collector="net",
                identifiers="interface",
                lines=(
                    Line(name="received", kind="rate", fields=("rx_bytes",), scale=8 / 1000),
                    Line(name="sent", kind="rate", fields=("tx_bytes",), scale=8 / 1000),
                ),
            ),
            Graph(
                name="load",
                title="System Load Average",
                vertical_label="Load",
                collector="system",
                key="system",
                lines=(
                    Line(name="shortterm", kind="gauge", fields=("load1",), scale=0.01),
                    Line(name="midterm", kind="gauge", fields=("load5",), scale=0.01),
                    Line(name="longterm", kind="gauge", fields=("load15",), scale=0.01),
                ),
            ),
            Graph(
                name="uptime",
                title="System Uptime",
                vertical_label="Seconds",
                collector="system",
                key="system",
                lines=(Line(name="uptime", kind="gauge", fields=("uptime",)),),
            ),
            arc_graph("arcfreememory", "ARC Free Memory", "bytes", "free", "gauge", ("memory_free_bytes",)),
            arc_graph(
                "arcavailablememory", "ARC Available Memory", "bytes", "avail", "gauge", ("memory_available_bytes",)
            ),
            arc_graph("arcsize", "ARC Size", "bytes", "size", "gauge", ("size",)),
            arc_graph(
                "demandaccessespersecond",
                "Demand Accesses per Second",
                "accesses/s",
                "dread",
                "rate",
                DEMAND_DATA + DEMAND_METADATA,
            ),
            arc_graph(
                "demanddataaccessespersecond",
                "Demand Data Accesses per Second",
                "accesses/s",
                "ddread",
                "rate",
                DEMAND_DATA,
            ),
            arc_graph(
                "demandmetadataaccessespersecond",
                "Demand Metadata Accesses per Second",
                "accesses/s",
                "dmread",
                "rate",
                DEMAND_METADATA,
            ),
            arc_graph(
                "demanddatahitspersecond", "Demand Data Hits per Second", "hits/s", "ddhit", "rate", DEMAND_DATA[:1]
            ),
            arc_graph(
                "demanddataiohitspersecond",
                "Demand Data I/O Hits per Second",
                "hits/s",
                "ddioh",
                "rate",
                DEMAND_DATA[1:2],
            ),
            arc_graph(
                "demanddatamissespersecond",
                "Demand Data Misses per Second",
                "misses/s",
                "ddmis",
                "rate",
                DEMAND_DATA[2:],
            ),
            arc_graph(
                "demanddatahitpercentage",
                "Demand Data Hit Percentage",
                "hit%",
                "ddh",
                "share",
                part_first(DEMAND_DATA, 0),
            ),
            arc_graph(
                "demanddataiohitpercentage",
                "Demand Data I/O Hit Percentage",
                "hit%",
                "ddi",
                "share",
                part_first(DEMAND_DATA, 1),
            ),
            arc_graph(
                "demanddatamisspercentage",
                "Demand Data Miss Percentage",
                "misses%",
                "ddm",
                "share",
                part_first(DEMAND_DATA, 2),
            ),
            arc_graph(
                "demandmetadatahitspersecond",
                "Demand Metadata Hits per Second",
                "hits/s",
                "dmhit",
                "rate",
                DEMAND_METADATA[:1],
            ),
            arc_graph(
                "demandmetadataiohitspersecond",
                "Demand Metadata I/O Hits per Second",
                "hits/s",
                "dmioh",
                "rate",
                DEMAND_METADATA[1:2],
            ),
            arc_graph(
                "demandmetadatamissespersecond",
                "Demand Metadata Misses per Second",
                "misses/s",
                "dmmis",
                "rate",
                DEMAND_METADATA[2:],
            ),
            arc_graph(
                "demandmetadatahitpercentage",
                "Demand Metadata Hit Percentage",
                "hit%",
                "dmh",
                "share",
                part_first(DEMAND_METADATA, 0),
            ),
            arc_graph(
                "demandmetadataiohitpercentage",
                "Demand Metadata I/O Hit Percentage",
                "hit%",
                "dmi",
                "share",
                part_first(DEMAND_METADATA, 1),
            ),
            arc_graph(
                "demandmetadatamisspercentage",
                "Demand Metadata Miss Percentage",
                "misses%",
                "dmm",
                "share",
                part_first(DEMAND_METADATA, 2),
            ),
            arc_graph("l2archhitspersecond", "L2ARC Hits per Second", "hits/s", "l2hits", "rate", ("l2_hits",)),
            arc_graph("l2arcmissespersecond", "L2ARC Misses per Second", "misses/s", "l2miss", "rate", ("l2_misses",)),
            arc_graph(
                "totall2arcaccessespersecond",
                "Total L2ARC Accesses per Second",
                "accesses/s",
                "l2read",
                "rate",
                ("l2_hits", "l2_misses"),
            ),
            arc_graph("l2architpercentage", "L2ARC Hit Percentage", "hit%", "l2hit", "share", ("l2_hits", "l2_misses")),
            arc_graph(
                "l2arcmisspercentage", "L2ARC Miss Percentage", "misses%", "l2miss", "share", ("l2_misses", "l2_hits")
            ),
            arc_graph(
                "l2arcbytesreadpersecond",
                "L2ARC Bytes Read per Second",
                "bytes/s",
                "l2bytes",
                "rate",
                ("l2_read_bytes",),
            ),
            arc_graph(
                "l2arcbyteswrittenpersecond",
                "L2ARC Bytes Written per Second",
                "bytes/s",
                "l2wbytes",
                "rate",
                ("l2_write_bytes",),
            ),
            Graph(
                name="disktemp",
                title="Disk Temperature {identifier}",
                vertical_label="Celsius",
                collector="disk_temperature",
                identifiers="disk",
                lines=(Line(name="temperature_value", kind="gauge", fields=("temperature",), scale=0.001),),
                skip_zeros=True,
            ),
            ups_graph("upscharge", "UPS Charging", "Percentage", ups_line("charge", "battery_charge")),
            ups_graph("upsruntime", "UPS Runtime", "Seconds", ups_line("runtime", "battery_runtime", scale=1)),
            ups_graph(
                "upsvoltage",
                "UPS Voltage",
                "Volts",
                ups_line("voltage", "battery_voltage", identifier="battery"),
                ups_line("voltage", "input_voltage", identifier="input"),
                ups_line("voltage", "output_voltage", identifier="output"),
            ),
            ups_graph("upscurrent", "UPS Input Current", "Ampere", ups_line("current", "input_current")),
            ups_graph("upsfrequency", "UPS Input Frequency", "Hz", ups_line("frequency", "input_frequency")),
            ups_graph("upsload", "UPS Input Load", "Percentage", ups_line("load", "load")),
            ups_graph("upstemperature", "UPS Temperature", "Celsius", ups_line("temperature", "temperature")),
        )
    }
)


def raw_values(line: Line, ts: Sequence[int], series: MetricsSeries) -> Sequence[float | None]:
    fields = [series.fields[name] for name in line.fields]
    if line.kind == "gauge":
        return gauges(fields[0])
    rows = list(zip(*fields, strict=True))
    if line.kind == "busy":
        return busy_shares(ts, rows, series.resets)
    whole = rates(ts, [None if None in row else sum(value or 0 for value in row) for row in rows], series.resets)
    if line.kind == "rate":
        return whole
    return [
        None if part is None or total is None else 100 * part / total if total else 0
        for part, total in zip(rates(ts, fields[0], series.resets), whole, strict=True)
    ]


def line_values(line: Line, ts: Sequence[int], series: MetricsSeries) -> list[float | None]:
    """Return the value of a line at each time, or None at a time without one."""
    return [None if value is None else round(value * line.scale, 3) for value in raw_values(line, ts, series)]


def aggregate_lines(graph: Graph, legend: list[str], data: list[list[float]]) -> dict[str, dict[str, float]]:
    """Return the lowest, the average and the highest value of each line. A line without values is left out."""
    columns = {
        name: [row[index] for row in data if row[index] or not graph.skip_zeros]
        for index, name in enumerate(legend[1:], 1)
    }
    return {
        "min": {name: min(values) for name, values in columns.items() if values},
        "mean": {name: fmean(values) for name, values in columns.items() if values},
        "max": {name: max(values) for name, values in columns.items() if values},
    }


def translate(
    graph: Graph,
    identifier: str,
    start: int,
    end: int,
    aggregate: bool,
    ts: Sequence[int],
    entities: Sequence[MetricsSeries],
) -> ReportingGetDataResponse:
    """Return the answer of the reporting API for the history of the entities of one graph.

    The answer begins and ends with a point that has data. The newest samples are not saved yet, and with a 0 for them
    each graph would drop at its end. A time without data between two others is 0."""
    wanted = [line for line in graph.lines if line.identifier in (None, identifier)]
    lines = [(line, series) for series in entities for line in wanted]
    legend = ["time", *(line.name or series.key for line, series in lines)]
    rows: list[tuple[Any, ...]] = list(zip(ts, *(line_values(line, ts, series) for line, series in lines), strict=True))
    present = [index for index, row in enumerate(rows) if any(value is not None for value in row[1:])]
    data = []
    if present:
        data = [[0 if value is None else value for value in row] for row in rows[present[0] : present[-1] + 1]]
    return validate(ReportingGetDataResponse, {
            "name": graph.name,
            "identifier": identifier,
            "data": data,
            "aggregations": aggregate_lines(graph, legend, data) if aggregate else None,
            "start": start,
            "end": end,
            "legend": legend,
        }
    )
