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
    with mock(
        "reporting.netdata_graph",
        """
        async def mock(self, name, query):
            from middlewared.api.current import ReportingGetDataResponse

            assert name == "disktemp"

            def response(identifier, aggregations):
                return ReportingGetDataResponse(
                    name="disktemp", identifier=identifier, data=[], aggregations=aggregations,
                    start=1, end=86400, legend=["time", "temperature_value"],
                )

            return [
                response("sda | Type: HDD | Model: M1 | Serial: S1", {
                    "min": {"temperature_value": 30.0},
                    "mean": {"temperature_value": 35.5},
                    "max": {"temperature_value": 41.0},
                }),
                response("sdb | Type: HDD | Model: M2 | Serial: S2", None),
                response("sdc | Type: HDD | Model: M3 | Serial: S3", {
                    "min": {"temperature_value": 20.0},
                    "mean": {"temperature_value": 20.0},
                    "max": {"temperature_value": 20.0},
                }),
            ]
    """,
    ):
        assert call("disk.temperature_agg", ["sda", "sdb"], 1) == {"sda": {"min": 30.0, "max": 41.0, "avg": 35.5}}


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
                    key="", datetime=datetime(2026, 1, 1), last_occurrence=datetime(2026, 1, 1), dismissed=False,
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
