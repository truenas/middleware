import errno
from itertools import pairwise
import time

import pytest

from middlewared.service_exception import CallError, ValidationErrors
from middlewared.test.integration.utils import call, poll

DATA = ("demand_data_hits", "demand_data_iohits", "demand_data_misses")
METADATA = ("demand_metadata_hits", "demand_metadata_iohits", "demand_metadata_misses")
# The title, the vertical label and the legend of each graph, in the order of the API. Clients depend on all of them.
# The legends of cpu and cputemp have a line for each thread.
GRAPHS = {
    "cpu": ("CPU Usage", "%CPU", None),
    "cputemp": ("CPU Temperature", "Celsius", None),
    "memory": ("Physical memory available", "Bytes", ["available"]),
    "disk": ("Disk I/O ({identifier})", "Kibibytes/s", ["reads", "writes"]),
    "interface": ("Interface Traffic ({identifier})", "Kilobits/s", ["received", "sent"]),
    "load": ("System Load Average", "Load", ["shortterm", "midterm", "longterm"]),
    "uptime": ("System Uptime", "Seconds", ["uptime"]),
    "arcfreememory": ("ARC Free Memory", "bytes", ["free"]),
    "arcavailablememory": ("ARC Available Memory", "bytes", ["avail"]),
    "arcsize": ("ARC Size", "bytes", ["size"]),
    "demandaccessespersecond": ("Demand Accesses per Second", "accesses/s", ["dread"]),
    "demanddataaccessespersecond": ("Demand Data Accesses per Second", "accesses/s", ["ddread"]),
    "demandmetadataaccessespersecond": ("Demand Metadata Accesses per Second", "accesses/s", ["dmread"]),
    "demanddatahitspersecond": ("Demand Data Hits per Second", "hits/s", ["ddhit"]),
    "demanddataiohitspersecond": ("Demand Data I/O Hits per Second", "hits/s", ["ddioh"]),
    "demanddatamissespersecond": ("Demand Data Misses per Second", "misses/s", ["ddmis"]),
    "demanddatahitpercentage": ("Demand Data Hit Percentage", "hit%", ["ddh"]),
    "demanddataiohitpercentage": ("Demand Data I/O Hit Percentage", "hit%", ["ddi"]),
    "demanddatamisspercentage": ("Demand Data Miss Percentage", "misses%", ["ddm"]),
    "demandmetadatahitspersecond": ("Demand Metadata Hits per Second", "hits/s", ["dmhit"]),
    "demandmetadataiohitspersecond": ("Demand Metadata I/O Hits per Second", "hits/s", ["dmioh"]),
    "demandmetadatamissespersecond": ("Demand Metadata Misses per Second", "misses/s", ["dmmis"]),
    "demandmetadatahitpercentage": ("Demand Metadata Hit Percentage", "hit%", ["dmh"]),
    "demandmetadataiohitpercentage": ("Demand Metadata I/O Hit Percentage", "hit%", ["dmi"]),
    "demandmetadatamisspercentage": ("Demand Metadata Miss Percentage", "misses%", ["dmm"]),
    "l2archhitspersecond": ("L2ARC Hits per Second", "hits/s", ["l2hits"]),
    "l2arcmissespersecond": ("L2ARC Misses per Second", "misses/s", ["l2miss"]),
    "totall2arcaccessespersecond": ("Total L2ARC Accesses per Second", "accesses/s", ["l2read"]),
    "l2architpercentage": ("L2ARC Hit Percentage", "hit%", ["l2hit"]),
    "l2arcmisspercentage": ("L2ARC Miss Percentage", "misses%", ["l2miss"]),
    "l2arcbytesreadpersecond": ("L2ARC Bytes Read per Second", "bytes/s", ["l2bytes"]),
    "l2arcbyteswrittenpersecond": ("L2ARC Bytes Written per Second", "bytes/s", ["l2wbytes"]),
    "disktemp": ("Disk Temperature {identifier}", "Celsius", ["temperature_value"]),
    "upscharge": ("UPS Charging", "Percentage", ["charge"]),
    "upsruntime": ("UPS Runtime", "Seconds", ["runtime"]),
    "upsvoltage": ("UPS Voltage", "Volts", ["voltage"]),
    "upscurrent": ("UPS Input Current", "Ampere", ["current"]),
    "upsfrequency": ("UPS Input Frequency", "Hz", ["frequency"]),
    "upsload": ("UPS Input Load", "Percentage", ["load"]),
    "upstemperature": ("UPS Temperature", "Celsius", ["temperature"]),
}
# The collector and the field of each line, and the number that the field is divided by
GAUGES = {
    "memory": ("memory", ["mem_available"], 1),
    "load": ("system", ["load1", "load5", "load15"], 100),
    "uptime": ("system", ["uptime"], 1),
    "arcfreememory": ("arc", ["memory_free_bytes"], 1),
    "arcavailablememory": ("arc", ["memory_available_bytes"], 1),
    "arcsize": ("arc", ["size"], 1),
}
# The fields of the ARC that each line adds up
ARC_RATES = {
    "demandaccessespersecond": DATA + METADATA,
    "demanddataaccessespersecond": DATA,
    "demandmetadataaccessespersecond": METADATA,
    "demanddatahitspersecond": DATA[:1],
    "demanddataiohitspersecond": DATA[1:2],
    "demanddatamissespersecond": DATA[2:],
    "demandmetadatahitspersecond": METADATA[:1],
    "demandmetadataiohitspersecond": METADATA[1:2],
    "demandmetadatamissespersecond": METADATA[2:],
    "l2archhitspersecond": ("l2_hits",),
    "l2arcmissespersecond": ("l2_misses",),
    "totall2arcaccessespersecond": ("l2_hits", "l2_misses"),
    "l2arcbytesreadpersecond": ("l2_read_bytes",),
    "l2arcbyteswrittenpersecond": ("l2_write_bytes",),
}
# The graphs of the shares that are 100% together, and the graph of the sum
ARC_SHARES = {
    "demanddataaccessespersecond": (
        ["demanddatahitpercentage", "demanddataiohitpercentage", "demanddatamisspercentage"],
        ["demanddatahitspersecond", "demanddataiohitspersecond", "demanddatamissespersecond"],
    ),
    "demandmetadataaccessespersecond": (
        ["demandmetadatahitpercentage", "demandmetadataiohitpercentage", "demandmetadatamisspercentage"],
        ["demandmetadatahitspersecond", "demandmetadataiohitspersecond", "demandmetadatamissespersecond"],
    ),
    "totall2arcaccessespersecond": (
        ["l2architpercentage", "l2arcmisspercentage"],
        ["l2archhitspersecond", "l2arcmissespersecond"],
    ),
}
NO_AGGREGATIONS = {"min": {}, "mean": {}, "max": {}}
YEAR = 365 * 86400


def recent_period():
    """10 minutes that ended a short time ago. The samples are saved once a minute, and new ones would change the
    answers during a test."""
    end = int(time.time()) - 120
    return {"start": end - 600, "end": end}


@pytest.fixture(scope="module")
def period():
    """A period with some samples of the collectors that have an interval of 1 minute."""
    return poll(
        recent_period,
        condition=lambda value: len(call("reporting.graph", "arcsize", value)[0]["data"]) > 2,
        timeout=600,
        message="There are no samples of the ARC",
    )


@pytest.fixture(scope="module")
def graphs():
    return {graph["name"]: graph for graph in call("reporting.graphs")}


@pytest.fixture(scope="module")
def disk(graphs):
    """The identifier of a disk in the reporting API, and the key of its history."""
    names = {entity["name"]: entity["key"] for entity in entities("disk")}
    return next(
        (text, names[text.split(" | ")[0]]) for text in graphs["disk"]["identifiers"] if text.split(" | ")[0] in names
    )


def entities(collector):
    return next(row["entities"] for row in call("metrics.list") if row["name"] == collector)


def history(collector, key, fields, period):
    """The times, the rows and the resets of one entity. A graph has the same times."""
    query = {"collector": collector, "entities": [key], "fields": list(fields), "points": 3000, **period}
    result = call("metrics.query", query)
    series = result["entities"][0]
    return result["ts"], list(zip(*(series["fields"][field] for field in fields))), series["resets"]


def rates(collector, key, fields, period):
    """The changes per second of the sum of the fields, where both rows are there."""
    ts, rows, resets = history(collector, key, fields, period)
    result = {}
    for (time1, row1), (time2, row2) in pairwise(zip(ts, rows)):
        if None in row1 + row2 or sum(row2) < sum(row1) or any(time1 < reset <= time2 for reset in resets):
            continue
        result[time2] = (sum(row2) - sum(row1)) / (time2 - time1)
    return result


def lines(answer):
    """The values of each line of a graph by their times."""
    return {name: {row[0]: row[index] for row in answer["data"]} for index, name in enumerate(answer["legend"][1:], 1)}


def approx(value):
    # The values have three digits after the point
    return pytest.approx(value, abs=0.00051)


def test_list_of_graphs(graphs):
    assert list(graphs) == list(GRAPHS)
    for name, (title, vertical_label, _) in GRAPHS.items():
        assert (graphs[name]["title"], graphs[name]["vertical_label"]) == (title, vertical_label)
        assert (graphs[name]["identifiers"] is not None) == (name in ("disk", "disktemp", "interface", "upsvoltage"))
    assert call("reporting.netdata_graphs") == list(graphs.values())
    assert call("reporting.graphs", [["name", "=", "cpu"]], {"get": True}) == graphs["cpu"]
    assert call("reporting.graphs", [], {"count": True}) == len(GRAPHS)


def test_identifiers(graphs):
    assert sorted(graphs["interface"]["identifiers"]) == sorted(row["name"] for row in call("interface.query"))
    assert graphs["upsvoltage"]["identifiers"] == ["battery", "input", "output"]
    assert graphs["disk"]["identifiers"] == graphs["disktemp"]["identifiers"]
    disks = {row["name"]: row for row in call("disk.query")}
    identifiers = {text.split(" | ")[0]: text for text in graphs["disk"]["identifiers"]}
    assert disks.keys() <= identifiers.keys()
    for name, row in disks.items():
        kind, model, serial = identifiers[name].split(" | ")[1:]
        assert (kind, serial) == (f"Type: {row['type']}", f"Serial: {row['serial'] or 'Unknown'}")
        # The models of disk.query have underscores in place of spaces
        assert model.replace(" ", "_") == f"Model:_{row['model'] or 'Unknown'}".replace(" ", "_")


@pytest.mark.parametrize("name", GRAPHS)
def test_answer(graphs, period, name):
    answers = call("reporting.graph", name, period)
    assert [answer["identifier"] for answer in answers] == (graphs[name]["identifiers"] or [name])
    for answer in answers:
        assert answer["name"] == name
        assert (answer["start"], answer["end"]) == (period["start"], period["end"])
        assert answer["legend"][0] == "time"
        if GRAPHS[name][2] is not None:
            assert answer["legend"][1:] == GRAPHS[name][2]

        times = [row[0] for row in answer["data"]]
        assert times == sorted(set(times))
        for line, values in lines(answer).items():
            used = [value for value in values.values() if value or not name.startswith(("cputemp", "disktemp", "ups"))]
            if not used:
                assert all(line not in rows for rows in answer["aggregations"].values())
                continue
            assert answer["aggregations"]["min"][line] == min(used)
            assert answer["aggregations"]["mean"][line] == pytest.approx(sum(used) / len(used))
            assert answer["aggregations"]["max"][line] == max(used)


def test_threads(period):
    """The web UI removes the line of the whole CPU by its position."""
    legend = call("reporting.graph", "cpu", period)[0]["legend"]
    threads = [f"cpu{number}" for number in range(call("system.cpu_info")["core_count"])]
    assert legend == ["time", "cpu", *threads]
    legend = call("reporting.graph", "cputemp", period)[0]["legend"]
    assert (legend[0], legend[-1], sorted(legend[1:-1])) == ("time", "cpu", sorted(threads))


def test_cpu(period):
    fields = ("user", "nice", "system", "irq", "softirq", "steal", "idle", "iowait")
    graph = lines(call("reporting.graph", "cpu", period)[0])
    for name in ("cpu", "cpu0"):
        ts, rows, _ = history("cpu", name, fields, period)
        compared = 0
        for (_, row1), (time2, row2) in pairwise(zip(ts, rows)):
            if None in row1 + row2:
                continue
            changes = [after - before for before, after in zip(row1, row2)]
            if sum(changes) > 0:
                # The library rounds the share to a tenth of a percent
                assert graph[name][time2] == pytest.approx(100 * sum(changes[:6]) / sum(changes), abs=0.051)
                compared += 1
        assert compared > 10


@pytest.mark.parametrize("name", GAUGES)
def test_gauges(period, name):
    collector, fields, divisor = GAUGES[name]
    graph = call("reporting.graph", name, period)[0]
    ts, rows, _ = history(collector, collector, fields, period)
    expected = {time1: [value / divisor for value in row] for time1, row in zip(ts, rows) if None not in row}
    assert len(expected) > 2
    found = {row[0]: row[1:] for row in graph["data"]}
    assert {time1: found[time1] for time1 in expected} == {time1: approx(row) for time1, row in expected.items()}


@pytest.mark.parametrize("name", ARC_RATES)
def test_arc_rates(period, name):
    graph = lines(call("reporting.graph", name, period)[0])[GRAPHS[name][2][0]]
    expected = rates("arc", "arc", ARC_RATES[name], period)
    assert expected
    assert {time1: graph[time1] for time1 in expected} == {time1: approx(rate) for time1, rate in expected.items()}


@pytest.mark.parametrize("total", ARC_SHARES)
def test_arc_shares(period, total):
    shares, parts = ARC_SHARES[total]
    values = {
        name: lines(call("reporting.graph", name, period)[0])[GRAPHS[name][2][0]] for name in (total, *shares, *parts)
    }
    for time1, rate in values[total].items():
        assert sum(values[name][time1] for name in shares) == pytest.approx(100 if rate else 0, abs=0.01)
        for share, part in zip(shares, parts):
            if rate > 1:
                assert values[share][time1] == pytest.approx(100 * values[part][time1] / rate, abs=0.2)


def test_disk(disk, period):
    identifier, key = disk
    answers = call("reporting.netdata_get_data", [{"name": "disk", "identifier": identifier}], period)
    assert [(answer["name"], answer["identifier"]) for answer in answers] == [("disk", identifier)]
    graph = lines(answers[0])
    for line, field in (("reads", "rd_bytes"), ("writes", "wr_bytes")):
        expected = rates("disk", key, [field], period)
        assert expected
        for time1, rate in expected.items():
            assert graph[line][time1] == approx(rate / 1024)


def test_interface(graphs, period):
    recorded = {entity["key"] for entity in entities("net")}
    name = next(name for name in graphs["interface"]["identifiers"] if name in recorded)
    graph = lines(call("reporting.netdata_get_data", [{"name": "interface", "identifier": name}], period)[0])
    for line, field in (("received", "rx_bytes"), ("sent", "tx_bytes")):
        expected = rates("net", name, [field], period)
        assert expected
        for time1, rate in expected.items():
            assert graph[line][time1] == approx(rate * 8 / 1000)


def test_disk_temperature(graphs):
    period = recent_period()
    period["start"] -= 86400
    keys = {entity["name"]: entity["key"] for entity in entities("disk_temperature")}
    answers = {answer["identifier"]: answer for answer in call("reporting.graph", "disktemp", period)}
    for identifier in graphs["disktemp"]["identifiers"]:
        key = keys.get(identifier.split(" | ")[0])
        expected = {}
        if key is not None:
            ts, rows, _ = history("disk_temperature", key, ["temperature"], period)
            expected = {time1: value / 1000 for time1, (value,) in zip(ts, rows) if value is not None}
        graph = lines(answers[identifier])["temperature_value"]
        assert bool(graph) == bool(expected)
        for time1, value in expected.items():
            assert graph[time1] == approx(value)


def test_the_methods_give_the_same_answer(period):
    expected = call("reporting.graph", "memory", period)
    assert expected[0]["data"]
    assert call("reporting.netdata_graph", "memory", period) == expected
    assert call("reporting.get_data", [{"name": "memory"}], period) == expected
    assert call("reporting.netdata_get_data", [{"name": "memory"}], period) == expected


def test_several_graphs(disk, period):
    identifier, _ = disk
    wanted = [{"name": "memory"}, {"name": "disk", "identifier": identifier}, {"name": "load"}, {"name": "memory"}]
    answers = call("reporting.get_data", wanted, period)
    assert [(answer["name"], answer["identifier"]) for answer in answers] == [
        ("memory", "memory"),
        ("disk", identifier),
        ("load", "load"),
    ]
    assert all(answer["data"] for answer in answers)


def test_without_aggregations(period):
    with_aggregations = call("reporting.graph", "memory", period)[0]
    without = call("reporting.graph", "memory", {**period, "aggregate": False})[0]
    assert without == {**with_aggregations, "aggregations": None}


@pytest.mark.parametrize(
    "query,seconds",
    [
        ({}, 3600),
        ({"page": 2}, 2 * 3600),
        ({"unit": "HOUR"}, 3600),
        ({"unit": "DAY"}, 86400),
        ({"unit": "WEEK"}, 7 * 86400),
        ({"unit": "MONTH"}, 30 * 86400),
        ({"unit": "YEAR"}, YEAR),
        ({"unit": "HOUR", "page": 3}, 3 * 3600),
    ],
)
def test_range(query, seconds):
    before = int(time.time())
    answer = call("reporting.graph", "cpu", query)[0]
    assert before <= answer["end"] <= time.time()
    assert answer["end"] - answer["start"] == seconds
    assert len(answer["data"]) < 3000


def test_range_with_only_one_end():
    now = int(time.time())
    answer = call("reporting.graph", "memory", {"end": now - 60})[0]
    assert (answer["start"], answer["end"]) == (now - 3660, now - 60)
    answer = call("reporting.graph", "memory", {"start": now - 600})[0]
    assert answer["start"] == now - 600
    assert now <= answer["end"] <= time.time()


def test_range_in_the_wrong_order(period):
    expected = call("reporting.graph", "memory", period)[0]
    answer = call("reporting.graph", "memory", {"start": period["end"], "end": period["start"]})[0]
    assert (answer["start"], answer["end"]) == (period["end"], period["start"])
    assert answer["data"] == expected["data"]


def test_no_drop_at_the_end():
    """The newest samples are not saved yet, and a client can ask for a time that is later than now."""
    now = int(time.time())
    for name in ("memory", "uptime", "arcsize"):
        data = call("reporting.graph", name, {"start": now - 600, "end": now + 600})[0]["data"]
        assert data[0][1] and data[-1][1]
        assert data[-1][0] <= time.time()


@pytest.mark.parametrize("start,end", [(-3 * YEAR, -2 * YEAR), (3600, 7200), (YEAR * 10000, YEAR * 10001)])
def test_range_without_data(disk, start, end):
    # A range in the future ends now, and it has a sample for a moment when the samples are saved
    if time.time() % 60 < 5:
        time.sleep(5)
    now = int(time.time())
    wanted = [{"name": "memory"}, {"name": "disk", "identifier": disk[0]}]
    answers = call("reporting.get_data", wanted, {"start": now + start, "end": now + end})
    assert [answer["legend"][1:] for answer in answers] == [GRAPHS["memory"][2], GRAPHS["disk"][2]]
    for answer in answers:
        assert (answer["data"], answer["aggregations"]) == ([], NO_AGGREGATIONS)
        assert (answer["start"], answer["end"]) == (now + start, now + end)


def test_identifiers_of_the_ups_voltage(period):
    wanted = [{"name": "upsvoltage", "identifier": identifier} for identifier in ("output", "canary", None, "battery")]
    answers = call("reporting.get_data", wanted, period)
    assert [answer["identifier"] for answer in answers] == ["output", "battery"]


def test_unknown_disk(disk, period):
    text, _ = disk
    _, _, rest = text.partition(" | ")
    # After a boot, the name can belong to another disk. Its history must not come for the old text.
    for identifier in ("canary", text.split(" | ")[0], f"{text}canary", f"sdzz | {rest}", None):
        for name in ("disk", "disktemp"):
            assert call("reporting.get_data", [{"name": name, "identifier": identifier}], period) == []
    wanted = [{"name": "disk", "identifier": "canary"}, {"name": "disk", "identifier": text}]
    assert [answer["identifier"] for answer in call("reporting.get_data", wanted, period)] == [text]


def test_unknown_interface(period):
    answer = call("reporting.get_data", [{"name": "interface", "identifier": "canary"}], period)[0]
    assert (answer["identifier"], answer["legend"]) == ("canary", ["time", "received", "sent"])
    assert (answer["data"], answer["aggregations"]) == ([], NO_AGGREGATIONS)


@pytest.mark.parametrize("method", ["reporting.graph", "reporting.netdata_graph"])
def test_unknown_graph(method):
    with pytest.raises(CallError) as error:
        call(method, "canary", {})
    assert error.value.errno == errno.ENOENT
    assert error.value.errmsg == "'canary' is not a valid graph plugin."


def test_graph_that_was_removed():
    with pytest.raises(CallError) as error:
        call("reporting.get_data", [{"name": "processes"}], {})
    assert error.value.errno == errno.ENOENT


@pytest.mark.parametrize(
    "query,attribute",
    [
        ({"unit": "HOUR", "start": 1}, "reporting_query.start"),
        ({"unit": "HOUR", "end": 1}, "reporting_query.end"),
        ({"unit": "CANARY"}, "query.unit"),
        ({"page": 0}, "query.page"),
    ],
)
def test_invalid_range(query, attribute):
    with pytest.raises(ValidationErrors) as error:
        call("reporting.get_data", [{"name": "cpu"}], query)
    assert [e.attribute for e in error.value.errors] == [attribute]
