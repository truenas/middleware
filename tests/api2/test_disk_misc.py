import time

import pytest

from middlewared.service_exception import CallError
from middlewared.test.integration.utils import call
from middlewared.test.integration.utils.mock import mock


def test_temperatures():
    names = [d["name"] for d in call("disk.query")]
    temperatures = call("disk.temperatures")
    assert set(temperatures) == set(names)

    assert call("disk.temperatures", names[:1]) == {names[0]: temperatures[names[0]]}

    with_thresholds = call("disk.temperatures", names[:1], True)
    assert list(with_thresholds) == names[:1]
    current, critical = with_thresholds[names[0]]
    assert current == temperatures[names[0]]
    assert critical is None or isinstance(critical, int)


def test_temperature_agg():
    names = [disk["name"] for disk in call("disk.query")][:3]
    with mock(
        "metrics.query",
        """
        def mock(self, query):
            from middlewared.api.current import MetricsHistory, MetricsSeries

            assert (query.collector, query.fields) == ("disk_temperature", ["temperature"])
            assert query.end - query.start == 86400
            samples = [[30000, None, 41000, 35500], [None] * 4, [0, 20000, 20000, 20000]]
            return MetricsHistory(
                step=300, ts=[300, 600, 900, 1200], failovers=[],
                entities=[
                    MetricsSeries(key=key, name=None, fields={"temperature": values}, resets=[])
                    for key, values in zip(query.entities, samples)
                ],
            )
    """,
    ):
        answer = call("disk.temperature_agg", names, 1)

    # The answer is in the order of the names of the disks
    assert set(answer) == set(names)
    assert list(answer.values()) == [
        # A single missing sample has the value before it
        {"min": 30.0, "max": 41.0, "avg": 34.125},
        {"min": None, "max": None, "avg": None},
        {"min": 20.0, "max": 20.0, "avg": 20.0},
    ]


def test_temperature_agg_of_the_history():
    disks = [disk["name"] for disk in call("disk.query")]
    now = int(time.time())
    history = call(
        "metrics.query",
        {"collector": "disk_temperature", "fields": ["temperature"], "start": now - 7 * 86400, "end": now, "points": 3000},
    )
    expected = {}
    for entity in history["entities"]:
        values = [value / 1000 for value in entity["fields"]["temperature"] if value]
        if entity["name"] in disks:
            expected[entity["name"]] = (min(values, default=None), max(values, default=None))
    answer = call("disk.temperature_agg", [*disks, "sdzzz"])

    assert answer.keys() == set(disks)
    # A new sample can be there since the query
    assert {name: (value["min"], value["max"]) for name, value in answer.items()} == expected or (
        int(time.time()) // 300 > now // 300
    )


def test_temperature_alerts():
    names = [d["name"] for d in call("disk.query")]
    with mock(
        "alert.list",
        f"""
        async def mock(self):
            from datetime import datetime
            from middlewared.api.current import Alert

            def alert(klass, device):
                return Alert(
                    uuid=device, source="", klass=klass, args={{"device": f"/dev/{{device}}"}}, node="Controller A",
                    key="", datetime_=datetime(2026, 1, 1), last_occurrence=datetime(2026, 1, 1), dismissed=False,
                    mail=None, text="", id=device, level="CRITICAL", formatted=None, one_shot=False,
                )

            return [
                alert("DiskTemperatureTooHot", {names[0]!r}),
                alert("DiskTemperatureTooHot", "sdzz"),
                alert("SMART", {names[0]!r}),
            ]
    """,
    ):
        alerts = call("disk.temperature_alerts", names)

    assert [a["args"]["device"] for a in alerts] == [f"/dev/{names[0]}"]


def test_retaste():
    assert call("disk.retaste", job=True) == "SUCCESS"


def test_retaste_by_serial():
    serial = call("disk.get_unused")[0]["serial"]
    assert call("disk.retaste", [serial], job=True) == "SUCCESS"


def test_smart_test_no_matching_disks():
    assert call("disk.smart_test", "SHORT", ["nonexistent"]) is None


@pytest.mark.parametrize("disks", [["*"], ["{serial}broken"]])
def test_smart_test_collects_failures(disks):
    with mock(
        "disk.get_disks",
        """
        def mock(self, name_filters=None):
            class Disk:
                def __init__(self, identifier):
                    self.identifier = identifier

                def smartctl_test(self, type_):
                    raise OSError(f"smartctl failed for {self.identifier} ({type_})")

            return [Disk("{serial}broken"), Disk("{serial}other")]
    """,
    ):
        with pytest.raises(CallError) as e:
            call("disk.smart_test", "SHORT", disks)

    if disks == ["*"]:
        assert e.value.errmsg == (
            "smartctl failed for {serial}broken (short)\n\nsmartctl failed for {serial}other (short)"
        )
    else:
        assert e.value.errmsg == "smartctl failed for {serial}broken (short)"
