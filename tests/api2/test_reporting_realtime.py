# Why SSH: the tests compare the live values with the kernel, and they need writes on a disk and a busy CPU.
from contextlib import contextmanager
import queue
import time

import pytest

from middlewared.test.integration.assets.account import unprivileged_user_client
from middlewared.test.integration.utils import call, client, pool, ssh

MIB = 1024 * 1024


# Expected topology of `metrics.system_stats` (and the matching
# `reporting.realtime` event payload). Mirrors `ReportingRealtimeEventSourceEvent`
# in src/middlewared/middlewared/api/v28_0_0/reporting.py.
#
# Top-level keys are fixed. Sub-keys are fixed for memory / zfs / disks. Sub-keys
# for cpu / interfaces / pools are host-dependent (per-core, per-interface,
# per-pool) and validated separately against system.cpu_info / interface.query /
# pool.query.
EXPECTED_STATS_TOPOLOGY: dict[str, frozenset[str] | None] = {
    "cpu": None,
    "disks": frozenset(
        {
            "busy",
            "read_bytes",
            "write_bytes",
            "read_ops",
            "write_ops",
        }
    ),
    "interfaces": None,
    "memory": frozenset(
        {
            "arc_size",
            "arc_free_memory",
            "arc_available_memory",
            "physical_memory_total",
            "physical_memory_available",
        }
    ),
    "pools": None,
    "zfs": frozenset(
        {
            "demand_accesses_per_second",
            "demand_data_accesses_per_second",
            "demand_metadata_accesses_per_second",
            "demand_data_hits_per_second",
            "demand_data_io_hits_per_second",
            "demand_data_misses_per_second",
            "demand_data_hit_percentage",
            "demand_data_io_hit_percentage",
            "demand_data_miss_percentage",
            "demand_metadata_hits_per_second",
            "demand_metadata_io_hits_per_second",
            "demand_metadata_misses_per_second",
            "demand_metadata_hit_percentage",
            "demand_metadata_io_hit_percentage",
            "demand_metadata_miss_percentage",
            "l2arc_hits_per_second",
            "l2arc_misses_per_second",
            "total_l2arc_accesses_per_second",
            "l2arc_access_hit_percentage",
            "l2arc_miss_percentage",
            "bytes_read_per_second_from_the_l2arc",
            "bytes_written_per_second_to_the_l2arc",
        }
    ),
}

EXPECTED_TOP_LEVEL_KEYS = frozenset(EXPECTED_STATS_TOPOLOGY)
EXPECTED_CPU_PER_CORE_KEYS = frozenset({"usage", "temp"})


def _collect_one_event(c, timeout=8):
    events = []

    def callback(type_, **message):
        events.append((type_, message.get("fields") or {}))

    c.subscribe("reporting.realtime", callback, sync=True)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and not events:
        time.sleep(0.5)
    assert events, "no reporting.realtime event received within timeout"
    return events[0][1]


def _assert_matches_topology(payload, label):
    assert payload.keys() == EXPECTED_TOP_LEVEL_KEYS, (
        f"{label}: {payload.keys() ^ EXPECTED_TOP_LEVEL_KEYS}"
    )
    for top_key, expected_subkeys in EXPECTED_STATS_TOPOLOGY.items():
        if expected_subkeys is None:
            # Host-dependent block — only assert it's a dict here.
            assert isinstance(payload[top_key], dict), f"{label}.{top_key}"
            continue
        assert payload[top_key].keys() == expected_subkeys, (
            f"{label}.{top_key}: {payload[top_key].keys() ^ expected_subkeys}"
        )


@pytest.fixture(scope="module")
def realtime_event():
    with client() as c:
        return _collect_one_event(c)


def test_reporting_realtime():
    with unprivileged_user_client(["REPORTING_READ"]) as c:
        events = []

        def callback(type, **message):
            events.append((type, message))

        c.subscribe("reporting.realtime", callback, sync=True)

        time.sleep(5)

        assert events


def test_realtime_event_topology(realtime_event):
    _assert_matches_topology(realtime_event, "event")


def test_realtime_event_memory_values(realtime_event):
    memory = realtime_event["memory"]
    for key, value in memory.items():
        assert isinstance(value, int) and value >= 0, f"{key}: {value!r}"
    assert memory["physical_memory_total"] > 0


def test_realtime_event_zfs_values(realtime_event):
    for key, value in realtime_event["zfs"].items():
        assert value >= 0, f"{key}: {value!r}"


def test_realtime_event_disks_values(realtime_event):
    for key, value in realtime_event["disks"].items():
        assert isinstance(value, (int, float)) and value >= 0, f"{key}: {value!r}"


def test_realtime_event_cpu_keys(realtime_event):
    core_count = call("system.cpu_info")["core_count"]
    expected = frozenset({"cpu"} | {f"cpu{i}" for i in range(core_count)})
    assert realtime_event["cpu"].keys() == expected
    for core, sub in realtime_event["cpu"].items():
        assert sub.keys() == EXPECTED_CPU_PER_CORE_KEYS


def test_realtime_event_matches_internal_stats_call():
    """
    Cross-check: `metrics.system_stats` is the private synchronous RPC the
    event source itself drives. Calling it directly and subscribing to the
    event must produce the same payload structure with consistent values for
    stable fields (physical_memory_total, top-level keys).

    Per-second rate fields drift between the two reads, so we only assert
    structural equivalence and exactness on values that don't change at runtime.
    """
    stats = call("metrics.system_stats")

    with client() as c:
        event = _collect_one_event(c)

    _assert_matches_topology(stats, "stats")
    _assert_matches_topology(event, "event")
    assert event["cpu"].keys() == stats["cpu"].keys()
    assert (
        event["memory"]["physical_memory_total"]
        == stats["memory"]["physical_memory_total"]
    )


def test_realtime_pool_keys_match_pool_query(realtime_event):
    pool_names = frozenset(pool["name"] for pool in call("pool.query"))
    if not pool_names:
        pytest.fail("no imported pools — cannot validate event pool keys")
    # The realtime event has every imported pool including the boot pool; pool.query only
    # returns data pools. Allow the boot pool so it isn't flagged unexpected.
    allowed = pool_names | {call("boot.pool_name")}
    unexpected = realtime_event["pools"].keys() - allowed
    assert not unexpected, f"event reported pools not in pool.query: {unexpected}"
    for pool_name, sub in realtime_event["pools"].items():
        assert sub.keys() == {"available", "used", "total"}, pool_name
        assert sub["total"] == sub["available"] + sub["used"] > 0, pool_name


@contextmanager
def live(name):
    """Subscribe to an event and give the function that returns the next one with the time of its arrival."""
    events = queue.Queue()
    with client() as c:
        c.subscribe(name, lambda event_type, **message: events.put((time.monotonic(), message["fields"])), sync=True)
        yield lambda: events.get(timeout=30)


def test_time_between_events():
    start = time.monotonic()
    with live('reporting.realtime:{"interval": 3}') as next_event:
        times = [next_event()[0] for _ in range(3)]

    # The first event needs two reads, and the web UI should not wait long for it
    assert times[0] - start < 5
    assert [2.5 < after - before < 4.5 for before, after in zip(times, times[1:])] == [True, True]


def test_memory():
    total = int(ssh("awk '/^MemTotal:/ {print $2}' /proc/meminfo")) * 1024
    available = int(ssh("awk '/^MemAvailable:/ {print $2}' /proc/meminfo")) * 1024
    arc_size = int(ssh("awk '$1 == \"size\" {print $3}' /proc/spl/kstat/zfs/arcstats"))
    memory = call("metrics.system_stats")["memory"]

    assert memory["physical_memory_total"] == total
    assert memory["physical_memory_available"] == pytest.approx(available, rel=0.1)
    assert memory["arc_size"] == pytest.approx(arc_size, rel=0.1)


def test_a_busy_cpu():
    with live("reporting.realtime") as next_event:
        next_event()
        ssh("timeout 7 sh -c 'while :; do :; done'", check=False)
        end = time.monotonic()
        cpus = []
        while (event := next_event())[0] < end:
            cpus.append(event[1]["cpu"])

    threads = [max(value["usage"] for key, value in cpu.items() if key != "cpu") for cpu in cpus]
    assert max(threads) > 60
    assert all(0 <= value["usage"] <= 100 for cpu in cpus for value in cpu.values())
    for cpu in cpus:
        usage = cpu.pop("cpu")["usage"]
        assert usage == pytest.approx(sum(value["usage"] for value in cpu.values()) / len(cpu), abs=5)


def test_the_writes_of_a_disk():
    file = f"/mnt/{pool}/test_realtime"
    with live("reporting.realtime") as next_event:
        before, _ = next_event()
        try:
            ssh(f"dd if=/dev/urandom of={file} bs=1M count=300 conv=fsync")
        finally:
            ssh(f"rm -f {file}")
        end = time.monotonic()
        written = 0
        while before < end:
            arrival, event = next_event()
            written += event["disks"]["write_bytes"] * (arrival - before)
            before = arrival
            assert event["disks"]["busy"] <= 1000

    # Each disk of the pool has its share of the data, and a mirror has all of it on each disk
    assert written > 280 * MIB


def test_arc_reads():
    file = f"/mnt/{pool}/test_realtime"
    try:
        ssh(f"dd if=/dev/urandom of={file} bs=1M count=100 conv=fsync")
        with live("reporting.realtime") as next_event:
            next_event()
            ssh(f"timeout 5 sh -c 'while :; do cat {file} > /dev/null; done'", check=False)
            events = [next_event()[1]["zfs"] for _ in range(3)]
    finally:
        ssh(f"rm -f {file}")

    zfs = max(events, key=lambda values: values["demand_data_hits_per_second"])
    assert zfs["demand_data_hits_per_second"] > 100
    assert zfs["demand_data_hit_percentage"] > 50
    for kind in ("demand_data", "demand_metadata"):
        parts = [zfs[f"{kind}_{name}_percentage"] for name in ("hit", "io_hit", "miss")]
        # There can be a second without any metadata reads, because ZFS has all of it in the cache
        if zfs[f"{kind}_accesses_per_second"]:
            assert sum(parts) == pytest.approx(100, abs=2)
        rates = [zfs[f"{kind}_{name}_per_second"] for name in ("hits", "io_hits", "misses")]
        assert sum(rates) == pytest.approx(zfs[f"{kind}_accesses_per_second"], abs=2)


def test_interfaces():
    interfaces = {interface["name"]: interface["state"]["link_state"] for interface in call("interface.query")}
    result = call("metrics.system_stats")["interfaces"]

    assert {name: value["link_state"] for name, value in result.items()} == interfaces
    for name, value in result.items():
        assert value["received_bytes_rate"] >= 0 and value["sent_bytes_rate"] >= 0, name
    # The answers of the API go through one of them
    assert any(value["sent_bytes_rate"] > 0 for value in result.values())


def test_pools_have_the_stored_usage():
    now = int(time.time())
    history = call(
        "metrics.query", {"collector": "pool_usage", "fields": ["used", "available"], "start": now - 900, "end": now}
    )
    stored = {}
    for entity in history["entities"]:
        rows = zip(entity["fields"]["used"], entity["fields"]["available"])
        stored[entity["name"]] = [{"used": u, "available": a, "total": u + a} for u, a in rows if u is not None]
    pools = call("metrics.system_stats")["pools"]

    assert pool in pools
    for name, usage in pools.items():
        # A new row can be there since the query
        assert usage == stored[name][-1] or int(time.time()) // 300 > now // 300


def test_cpu_temperatures():
    sensors = {"coretemp", "k10temp"} & set(ssh("cat /sys/class/hwmon/hwmon*/name || true").split())
    temperatures = call("metrics.cpu_temperatures")
    live_values = {key: value["temp"] for key, value in call("metrics.system_stats")["cpu"].items()}

    if not sensors:
        # Virtual machines have no sensor
        assert temperatures == {}
        assert set(live_values.values()) == {None}
        return
    assert temperatures.keys() == live_values.keys()
    assert all(0 < value < 120 for value in [*temperatures.values(), *live_values.values()])
