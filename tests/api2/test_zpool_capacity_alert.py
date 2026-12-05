import pytest

from middlewared.test.integration.utils import call, mock, pool


MOCK_METHOD = "zpool.query_impl"


def _mock_pool(capacity, name=pool):
    return {
        "name": name,
        "guid": 0,
        "status": "ONLINE",
        "healthy": True,
        "warning": False,
        "status_code": "OK",
        "status_detail": None,
        "properties": {
            "capacity": {
                "value": capacity,
                "raw": f"{capacity}%",
                "source": "NONE",
            }
        },
        "topology": None,
        "scan": None,
        "expand": None,
        "features": None,
    }


def test__does_not_emit_alert(request):
    with mock(MOCK_METHOD, return_value=[_mock_pool(50)]):
        assert call("alert.run_source", "ZpoolCapacity") == []


def test__emits_alert(request):
    with mock(MOCK_METHOD, return_value=[_mock_pool(85)]):
        alerts = call("alert.run_source", "ZpoolCapacity")
        assert len(alerts) == 1
        assert alerts[0]["klass"] == "ZpoolCapacityNotice"
        assert alerts[0]["key"] == f'["{pool}"]'
        assert alerts[0]["args"] == {"volume": pool, "capacity": 85}


@pytest.fixture
def source_blocked():
    """Keep scheduled checks from reading the mocked pools and raising alerts for them."""
    lock = call("alert.block_source", "ZpoolCapacity")
    try:
        yield
    finally:
        call("alert.unblock_source", lock)


def _run_source(*pools, current_alerts=()):
    with mock(MOCK_METHOD, return_value=list(pools)):
        return call("alert.run_source", "ZpoolCapacity", list(current_alerts))


def _by_pool(alerts):
    return {alert["args"]["volume"]: alert["klass"] for alert in alerts}


@pytest.mark.parametrize("threshold,klass,below", [
    (85, "ZpoolCapacityNotice", None),
    (90, "ZpoolCapacityWarning", "ZpoolCapacityNotice"),
    (95, "ZpoolCapacityCritical", "ZpoolCapacityWarning"),
])
def test__does_not_flap_alert(source_blocked, threshold, klass, below):
    # The alert is kept one point below its threshold, until the pool drops further.
    alerts = []
    for capacity, expected in [
        (threshold, klass),
        (threshold - 1, klass),
        (threshold - 2, below),
        (threshold - 1, below),
    ]:
        alerts = _run_source(_mock_pool(capacity), current_alerts=alerts)
        assert _by_pool(alerts).get(pool) == expected, capacity


@pytest.mark.parametrize("capacity,klass", [
    (84, None),
    (89, "ZpoolCapacityNotice"),
    (94, "ZpoolCapacityWarning"),
])
def test__threshold_boundary_does_not_hide_other_pools(source_blocked, capacity, klass):
    # A pool first seen one point below a threshold gets the alert for its capacity, and other pools keep theirs.
    other = f"{pool}-{capacity}"
    alerts = _run_source(_mock_pool(96), _mock_pool(capacity, other))
    assert _by_pool(alerts) == {pool: "ZpoolCapacityCritical", **({other: klass} if klass else {})}
