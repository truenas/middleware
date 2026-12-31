# Why SSH: the tests compare the answers of the API with the database, the configuration file and the start time of the
# daemon, and they need writes on a disk.
from contextlib import contextmanager
import errno
import json
import queue
import threading
import time

import pytest

from middlewared.service_exception import CallError, ValidationErrors
from middlewared.test.integration.assets.account import unprivileged_user_client
from middlewared.test.integration.assets.container import ALPINE_IMAGE_NAME, container, nsenter, resolve_image
from middlewared.test.integration.assets.pool import another_pool
from middlewared.test.integration.assets.roles import common_checks
from middlewared.test.integration.utils import call, client, poll, pool, ssh

SERVICE = "truenas_metrics"
DIRECTORY = "/var/db/system/metrics"
# The address of the HA link on each controller. A system without HA has none of them.
HA_LINK = {"169.254.10.1": "A", "169.254.10.2": "B"}
# Prints the number of counters that the kernel has for a network interface.
LINK_COUNTERS = """
import socket, struct
RTM_GETLINK, NLM_F_REQUEST, IFLA_STATS64 = 18, 1, 23
with socket.socket(socket.AF_NETLINK, socket.SOCK_RAW, socket.NETLINK_ROUTE) as s:
    s.send(struct.pack("=IHHIIBxHiII", 32, RTM_GETLINK, NLM_F_REQUEST, 0, 0, 0, 0, 1, 0, 0))
    answer = s.recv(65536)
position = 32
while position < len(answer):
    length, kind = struct.unpack_from("=HH", answer, position)
    if kind == IFLA_STATS64:
        print((length - 4) // 8)
    position += (length + 3) & ~3
"""
# Prints the name and the temperature of each disk that has a sensor.
TEMPERATURES = """
for file in $(ls -d /sys/block/*/device/hwmon*/temp1_input /sys/block/*/device/hwmon/hwmon*/temp1_input 2>/dev/null); do
    name=${file#/sys/block/}
    echo ${name%%/*} $(cat $file)
done
"""
MIB = 1024 * 1024


def sql(query):
    return ssh(f'sqlite3 -readonly {DIRECTORY}/metrics.db "{query}"').splitlines()


def collectors():
    return {collector["name"]: collector for collector in call("metrics.list")}


def cpu_query(end, **kwargs):
    return {"collector": "cpu", "fields": ["user", "system", "idle"], "start": end - 600, "end": end, **kwargs}


def newest_sample():
    result = call("metrics.query", cpu_query(int(time.time()) + 60, entities=["cpu"]))
    return max(
        (ts for ts, value in zip(result["ts"], result["entities"][0]["fields"]["idle"]) if value is not None),
        default=0,
    )


def start_time():
    return int(ssh(f"systemctl show -p ExecMainStartTimestamp --value --timestamp=unix {SERVICE}").strip().lstrip("@"))


def longest_gap(start):
    """The most seconds between two samples since `start`."""
    result = call("metrics.query", cpu_query(int(time.time()), entities=["cpu"], start=start))
    times = [ts for ts, value in zip(result["ts"], result["entities"][0]["fields"]["idle"]) if value is not None]
    return max(after - before for before, after in zip(times, times[1:]))


def wait_for_first_sample():
    # The daemon commits the first sample after its start, and then only once a minute.
    started = start_time()
    poll(newest_sample, condition=lambda ts: ts > started, timeout=30, message=f"{SERVICE} does not record")


def restart():
    assert call("service.control", "RESTART", SERVICE, job=True)
    wait_for_first_sample()


def daemon_config():
    return json.loads(ssh("cat /etc/truenas_metrics.json"))


@contextmanager
def running_queries():
    """Send queries all the time and give the list of their errors."""
    errors = []
    answered = threading.Event()
    stop = threading.Event()

    def run():
        with client() as c:
            while not stop.wait(0.05):
                try:
                    c.call("metrics.query", cpu_query(int(time.time())))
                    answered.set()
                except Exception as error:
                    errors.append(error)

    thread = threading.Thread(target=run)
    thread.start()
    try:
        assert answered.wait(30)
        yield errors
    finally:
        stop.set()
        thread.join()


def live_error(**kwargs):
    """Subscribe to metrics.live with arguments that are not valid and return the error."""
    with client() as c:
        payload = c.event_payload()
        c.subscribe(f"metrics.live:{json.dumps(kwargs)}", lambda *args, **kwargs: None, payload)
        assert payload["event"].wait(30)
        return payload["error"]


def pool_disk_keys(name=pool):
    topology = call("pool.query", [["name", "=", name]], {"get": True})["topology"]
    names = [device["disk"] for device in call("pool.flatten_topology", topology) if device["type"] == "DISK"]
    keys = [entity["key"] for entity in collectors()["disk"]["entities"] if entity["name"] in names]
    assert len(keys) == len(names)
    return keys


@contextmanager
def live(**kwargs):
    """Subscribe to metrics.live and give the function that returns the next event."""
    events = queue.Queue()
    with client() as c:
        name = f"metrics.live:{json.dumps(kwargs)}"
        c.subscribe(name, lambda event_type, **message: events.put(message["fields"]), sync=True)
        yield lambda: events.get(timeout=30)


def test_service_control():
    assert call("service.started", SERVICE)

    assert call("service.control", "STOP", SERVICE, job=True)
    try:
        assert not call("service.started", SERVICE)
        # The current values come from the kernel and not from the daemon
        with live(collector="cpu", fields=["idle"]) as next_event:
            assert next_event()["entities"]
    finally:
        assert call("service.control", "START", SERVICE, job=True)
    assert call("service.started", SERVICE)
    wait_for_first_sample()

    before = start_time()
    restart()
    assert start_time() > before


def test_config_file():
    config = daemon_config()
    links = [
        (HA_LINK[address["local"]], interface["ifname"])
        for interface in json.loads(ssh("ip -j -4 addr"))
        for address in interface["addr_info"]
        if address["local"] in HA_LINK
    ]
    recorded = [entity["name"] for entity in collectors()["net"]["entities"]]

    assert recorded
    if links:
        [(controller, ha_link)] = links
        assert config["controller"] == controller
        assert ha_link in config["ignore_interfaces"]
        assert ha_link not in recorded
    else:
        assert config["controller"] == ""


def test_list():
    found = collectors()

    cpus = [entity["name"] for entity in found["cpu"]["entities"]]
    assert cpus == ["cpu", *(f"cpu{number}" for number in range(int(ssh("nproc --all"))))]

    disks = {entity["name"]: entity["key"] for entity in found["disk"]["entities"] if entity["name"] is not None}
    assert disks.keys() == {disk["name"] for disk in call("disk.query")}

    assert {name: collector["interval"] for name, collector in found.items()} == {
        "arc": 60,
        "container": 5,
        "cpu": 5,
        "cpu_temperature": 60,
        "disk": 5,
        "disk_temperature": 300,
        "memory": 5,
        "net": 5,
        "pool_io": 60,
        "pool_usage": 300,
        "system": 60,
        "ups": 60,
        "vdev_io": 60,
    }
    for name, collector in found.items():
        columns = {row.split("|")[1] for row in sql(f"PRAGMA table_info({name}_5m)")}
        assert {field["name"] for field in collector["fields"]} == columns - {"ts", "entity_id"}


def test_the_kernel_has_no_values_without_a_field():
    """A new kernel can have new values. The fix is a new field in truenas_pymetrics."""
    fields = {
        name: [field["name"] for field in collector["fields"] if field["kind"] != "peak"]
        for name, collector in collectors().items()
    }

    # The first three columns are the numbers and the name of the device
    assert ssh("awk '{print NF - 3}' /proc/diskstats | sort -u").split() == [str(len(fields["disk"]))]
    assert len(ssh("head -n 1 /proc/stat").split()) - 1 == len(fields["cpu"])
    # The other fields are not in the counters of the kernel
    counters = [name for name in fields["net"] if not name.startswith("stack_") and name not in ("operstate", "speed")]
    assert int(ssh(f"python3 -c '{LINK_COUNTERS}'")) == len(counters)
    names = {"".join(filter(str.isalnum, line.split(":")[0])).lower() for line in ssh("cat /proc/meminfo").splitlines()}
    assert names - {name.replace("_", "") for name in fields["memory"]} == set()
    assert ssh("awk 'NR > 2 {print $1}' /proc/spl/kstat/zfs/arcstats").split() == fields["arc"]


@pytest.mark.parametrize(
    "name,fields,table,step",
    [
        ("arc", ["hits", "misses", "size"], "arc_1m", 60),
        ("cpu", ["user", "system", "idle"], "cpu_5s", 5),
        ("memory", ["mem_total", "mem_available", "dirty"], "memory_5s", 5),
        ("system", ["load1", "threads", "uptime", "intr"], "system_1m", 60),
    ],
)
def test_query_gives_the_stored_values(name, fields, table, step):
    # The first row of a collector with an interval of 60 seconds can be 2 minutes later than the start of the daemon
    newest = poll(
        lambda: sql(f"SELECT max(ts) FROM {table}")[0],
        condition=lambda ts: ts != "",
        timeout=130,
        message=f"{table} has no rows",
    )
    end = int(newest)
    query = {"collector": name, "entities": [name], "fields": fields, "start": end - 600, "end": end}
    result = call("metrics.query", query)
    series = result["entities"][0]["fields"]
    answer = [
        "|".join(map(str, row)) for row in zip(result["ts"], *(series[field] for field in fields)) if None not in row
    ]

    assert result["step"] == step
    assert answer == sql(
        f"SELECT ts, {', '.join(fields)} FROM {table} JOIN entities USING (entity_id) "
        f"WHERE collector = '{name}' AND key = '{name}' AND ts BETWEEN {end - 600} AND {end} ORDER BY ts"
    )


def test_query_all_fields_of_the_arc():
    fields = [field["name"] for field in collectors()["arc"]["fields"]]
    end = int(time.time())
    query = {"collector": "arc", "fields": fields, "start": end - 600, "end": end}
    [entity] = call("metrics.query", query)["entities"]

    assert list(entity["fields"]) == fields


def test_pool_usage():
    # A row is due each 5 minutes
    newest = poll(
        lambda: sql("SELECT max(ts) FROM pool_usage_5m")[0],
        condition=lambda ts: ts != "",
        timeout=310,
        message="pool_usage_5m has no rows",
    )
    end = int(newest)
    guid = ssh(f"zpool get -Hp -o value guid {pool}").strip()
    query = {"collector": "pool_usage", "entities": [guid], "fields": ["used", "available"], "start": end, "end": end}
    [entity] = call("metrics.query", query)["entities"]
    used, available = (entity["fields"][field][0] for field in ("used", "available"))
    size = sum(map(int, ssh(f"zfs list -Hp -d 0 -o used,avail {pool}").split()))

    assert {call("boot.pool_name"), pool} <= {entity["name"] for entity in collectors()["pool_usage"]["entities"]}
    assert entity["name"] == pool
    assert used > 0
    assert available > 0
    # Both values can change after the read, and their sum stays about the same
    assert abs(used + available - size) < size / 100


def test_pool_io():
    # The first row can be 2 minutes later than the start of the daemon
    newest = poll(
        lambda: sql("SELECT max(ts) FROM pool_io_1m")[0],
        condition=lambda ts: ts != "",
        timeout=130,
        message="pool_io_1m has no rows",
    )
    end = int(newest)
    instance = call("pool.query", [["name", "=", pool]], {"get": True})
    fields = ["size", "allocated", "fragmentation"]
    query = {"collector": "pool_io", "entities": [instance["guid"]], "fields": fields, "start": end, "end": end}
    [entity] = call("metrics.query", query)["entities"]
    size, allocated, fragmentation = (entity["fields"][field][0] for field in fields)
    expected = [int(value) for value in ssh(f"zpool list -Hp -o size,allocated,fragmentation {pool}").split()]
    names = {entity["key"]: entity["name"] for entity in collectors()["vdev_io"]["entities"]}

    assert entity["name"] == pool
    assert size == expected[0]
    # These values can change after the read
    assert abs(allocated - expected[1]) < size / 100
    assert abs(fragmentation - expected[2]) <= 1
    for vdev in instance["topology"]["data"]:
        # A vdev that is one disk has the name of the disk
        assert names[vdev["guid"]] == f"{pool}/data/{vdev['disk'] if vdev['type'] == 'DISK' else vdev['name']}"


def test_disk_temperature():
    # A row is due each 5 minutes
    newest = poll(
        lambda: sql("SELECT max(ts) FROM disk_temperature_5m")[0],
        condition=lambda ts: ts != "",
        timeout=310,
        message="disk_temperature_5m has no rows",
    )
    end = int(newest)
    query = {"collector": "disk_temperature", "fields": ["temperature"], "start": end, "end": end}
    stored = {
        entity["name"]: entity["fields"]["temperature"][0]
        for entity in call("metrics.query", query)["entities"]
        if entity["name"] is not None
    }
    # Virtual disks have no sensor
    kernel = {name: None for name in stored}
    for line in ssh(TEMPERATURES).splitlines():
        name, value = line.split()
        kernel[name] = int(value)

    assert stored.keys() == {disk["name"] for disk in call("disk.query")}
    assert {name for name, value in stored.items() if value is None} == {
        name for name, value in kernel.items() if value is None
    }
    assert all(abs(value - kernel[name]) <= 10_000 for name, value in stored.items() if value is not None)


def test_cpu_temperature():
    sensors = {"coretemp", "k10temp"} & set(ssh("cat /sys/class/hwmon/hwmon*/name || true").split())
    if not sensors:
        # Virtual machines have no sensor
        assert collectors()["cpu_temperature"]["entities"] == []
        return

    with live(collector="cpu_temperature", fields=["temperature"]) as next_event:
        entities = next_event()["entities"]
    values = [entity["fields"]["temperature"] for entity in entities]

    assert [entity["key"] for entity in entities] == [entity["key"] for entity in collectors()["cpu"]["entities"]]
    assert all(0 < value < 120_000 for value in values)
    assert min(values[1:]) <= values[0] <= max(values[1:])


def test_container():
    fields = ["cpu_user_usec", "cpu_system_usec", "memory_current", "threads", "dataset_wr_bytes", "disk_rd_bytes"]
    with container(resolve_image(ALPINE_IMAGE_NAME), start=True, name="test-metrics") as instance:
        query = {"collector": "container", "entities": [instance["uuid"]], "fields": fields}
        with live(**query) as next_event:
            # The first event can come before the dataset of the container is known
            [before] = [next_event() for _ in range(3)][-1]["entities"]
            restart()
            start = newest_sample()
            ssh(nsenter(instance, "dd if=/dev/urandom of=/test bs=1M count=100 conv=fsync"))
            ssh(nsenter(instance, "timeout 3 sh -c 'while :; do :; done'"), check=False)
            end = time.time()
            while (event := next_event())["ts"] < end:
                pass
        [after] = event["entities"]
        restart()
        [stored] = call("metrics.query", query | {"start": start, "end": newest_sample()})["entities"]

        assert {before["name"], after["name"], stored["name"]} == {"test-metrics"}
        assert {"key": instance["uuid"], "name": "test-metrics"} in collectors()["container"]["entities"]

    written = after["fields"]["dataset_wr_bytes"] - before["fields"]["dataset_wr_bytes"]
    assert 100 * MIB <= written < 110 * MIB
    cpu = sum(after["fields"][name] - before["fields"][name] for name in ("cpu_user_usec", "cpu_system_usec"))
    assert 3_000_000 <= cpu < 8_000_000
    assert 0 < after["fields"]["threads"] < 100
    assert MIB < after["fields"]["memory_current"] < 500 * MIB
    values = [value for value in stored["fields"]["dataset_wr_bytes"] if value is not None]
    assert values == sorted(values)
    assert values[-1] - values[0] >= 100 * MIB
    # The history of a container stays after it is deleted
    assert {"key": instance["uuid"], "name": None} in collectors()["container"]["entities"]


def test_query_without_entities():
    end = newest_sample()
    result = call("metrics.query", cpu_query(end, points=10))

    assert len(result["ts"]) <= 10
    assert all(ts % result["step"] == 0 for ts in result["ts"])
    entities = [{"key": entity["key"], "name": entity["name"]} for entity in result["entities"]]
    assert entities == collectors()["cpu"]["entities"]
    for entity in result["entities"]:
        assert {len(values) for values in entity["fields"].values()} == {len(result["ts"])}


def test_query_shows_the_writes_of_a_disk():
    keys = pool_disk_keys()
    file = f"/mnt/{pool}/test_metrics"
    restart()
    start = newest_sample()
    try:
        ssh(f"dd if=/dev/urandom of={file} bs=1M count=200 conv=fsync")
        restart()
    finally:
        ssh(f"rm -f {file}")
    end = newest_sample()

    query = {"collector": "disk", "entities": keys, "fields": ["wr_bytes"], "start": start, "end": end}
    result = call("metrics.query", query)
    written = [entity["fields"]["wr_bytes"][-1] - entity["fields"]["wr_bytes"][0] for entity in result["entities"]]
    assert sum(written) >= 200 * MIB


def test_query_unknown_entity():
    [entity] = call("metrics.query", cpu_query(newest_sample(), entities=["cpu-canary"]))["entities"]

    assert entity["key"] == "cpu-canary"
    assert entity["name"] is None
    assert {value for values in entity["fields"].values() for value in values} == {None}


@pytest.mark.parametrize(
    "change,attribute",
    [
        ({"collector": "canary"}, "query.collector"),
        ({"fields": ["user", "canary"]}, "query.fields"),
        ({"fields": []}, "query.fields"),
        ({"end": 0}, "query.end"),
        ({"points": 1}, "query.points"),
        ({"points": 3001}, "query.points"),
        # 3 fields of 200 entities at 1,000 points
        ({"entities": [f"cpu-canary{number}" for number in range(200)], "start": 0}, "query"),
    ],
)
def test_invalid_query(change, attribute):
    with pytest.raises(ValidationErrors) as error:
        call("metrics.query", cpu_query(int(time.time())) | change)
    assert [e.attribute for e in error.value.errors] == [attribute]


def test_live():
    # iowait can go down, and nothing in the test needs the others
    fields = ["user", "system", "idle"]
    columns = [1, 3, 4]

    def kernel():
        values = ssh("head -n 1 /proc/stat").split()
        return [int(values[column]) for column in columns]

    before = kernel()
    with live(collector="cpu", entities=["cpu"], fields=fields) as next_event:
        events = [next_event() for _ in range(3)]
    after = kernel()

    seconds = [new["ts"] - old["ts"] for old, new in zip(events, events[1:])]
    assert all(0.9 < value < 3 for value in seconds), seconds
    assert abs(events[-1]["ts"] - float(ssh("date +%s.%N"))) < 30
    rows = [before]
    for event in events:
        [entity] = event["entities"]
        assert (entity["key"], entity["name"], entity["reset"]) == ("cpu", "cpu", False)
        rows.append([entity["fields"][field] for field in fields])
    rows.append(after)
    for values in zip(*rows):
        assert list(values) == sorted(values)


@pytest.mark.parametrize("name", ["arc", "cpu", "cpu_temperature", "disk", "memory", "net", "system"])
def test_live_without_entities(name):
    collector = collectors()[name]
    # The name of an event is too short for all fields of the ARC
    fields = [field["name"] for field in collector["fields"] if field["kind"] != "peak"][:50]
    with live(collector=name, fields=fields) as next_event:
        entities = next_event()["entities"]

    assert [{"key": entity["key"], "name": entity["name"]} for entity in entities] == [
        entity for entity in collector["entities"] if entity["name"] is not None
    ]
    for entity in entities:
        assert list(entity["fields"]) == fields


def test_live_shows_the_writes_of_a_disk():
    # Nothing else writes to a new pool, so the disk writes only the data of the test
    with another_pool() as new_pool:
        call("pool.dataset.update", new_pool["name"], {"sync": "ALWAYS"})
        [key] = pool_disk_keys(new_pool["name"])
        with live(collector="disk", entities=[key], fields=["wr_bytes"]) as next_event:
            first = next_event()
            ssh(f"dd if=/dev/urandom of=/mnt/{new_pool['name']}/test_metrics bs=1M count=200 oflag=sync")
            end = float(ssh("date +%s.%N"))
            while (last := next_event())["ts"] < end:
                pass
    [before], [after] = first["entities"], last["entities"]
    assert after["fields"]["wr_bytes"] - before["fields"]["wr_bytes"] == pytest.approx(200 * MIB, rel=0.1)


def test_live_shows_the_writes_of_a_pool():
    kinds = ("data", "log")
    topology = (2, lambda disks: {kind: [{"type": "STRIPE", "disks": [disk]}] for kind, disk in zip(kinds, disks)})
    with another_pool(topology=topology) as new_pool:
        name = new_pool["name"]
        # ZFS now writes the data first to the log vdev and then to the data vdev
        call("pool.dataset.update", name, {"sync": "ALWAYS"})
        vdevs = [new_pool["topology"][kind][0] for kind in kinds]
        buckets = [field["name"] for field in collectors()["vdev_io"]["fields"] if field["name"].startswith("wr_disk_")]
        fields = ["wr_bytes", "wr_ios", *buckets]
        with (
            live(collector="pool_io", entities=[new_pool["guid"]], fields=fields) as next_pool,
            live(collector="vdev_io", entities=[vdev["guid"] for vdev in vdevs], fields=fields) as next_vdevs,
        ):
            before = next_pool()["entities"] + next_vdevs()["entities"]
            ssh(f"dd if=/dev/urandom of=/mnt/{name}/test_metrics bs=1M count=100 && zpool sync {name}")
            end = float(ssh("date +%s.%N"))
            after = []
            for next_event in (next_pool, next_vdevs):
                while (event := next_event())["ts"] < end:
                    pass
                after += event["entities"]

    assert [entity["name"] for entity in after] == [
        name,
        *(f"{name}/{kind}/{vdev['disk']}" for kind, vdev in zip(kinds, vdevs)),
    ]
    writes = [
        {field: new["fields"][field] - old["fields"][field] for field in fields} for old, new in zip(before, after)
    ]
    assert [entity["wr_bytes"] for entity in writes] == [pytest.approx(size * MIB, rel=0.1) for size in (200, 100, 100)]
    for entity in writes:
        # Each write is in one bucket of the latency
        assert sum(entity[bucket] for bucket in buckets) == pytest.approx(entity["wr_ios"], rel=0.05)


def test_live_unknown_entity():
    with live(collector="cpu", entities=["cpu-canary", "cpu0"], fields=["idle"]) as next_event:
        unknown, known = next_event()["entities"]

    assert unknown == {"key": "cpu-canary", "name": None, "fields": {"idle": None}, "reset": False}
    assert known["key"] == "cpu0"
    assert known["fields"]["idle"] is not None


@pytest.mark.parametrize(
    "change,attribute",
    [
        ({"collector": "canary"}, "collector"),
        # These reads can wait for the disks
        ({"collector": "disk_temperature", "fields": ["temperature"]}, "collector"),
        ({"collector": "pool_usage", "fields": ["used"]}, "collector"),
        ({"fields": ["user", "canary"]}, "fields"),
        ({"fields": ["busy_peak"]}, "fields"),
        ({"fields": []}, "fields"),
        ({"interval": 0}, "interval"),
        ({"interval": 301}, "interval"),
    ],
)
def test_invalid_live(change, attribute):
    error = live_error(**{"collector": "cpu", "fields": ["user"]} | change)
    assert error.startswith(f"[EINVAL] {attribute}: ")


def test_invalid_live_is_not_in_the_log():
    # A new name each time, because the log keeps the ones of earlier runs
    name = f"canary-{time.time_ns()}"
    assert name in live_error(collector=name, fields=["user"])
    time.sleep(1)
    assert name not in ssh("tail -n 200 /var/log/middlewared.log")


def test_update():
    old = call("metrics.config")
    limits = {name: value for name, value in old.items() if name != "id"}
    assert {name: daemon_config()[name] for name in limits} == limits

    before = start_time()
    assert call("metrics.update", {"keep_fine_days": old["keep_fine_days"]}) == old
    assert start_time() == before

    try:
        # Lower limits would delete the history of the system
        new = {"keep_fine_days": 30, "keep_5m_days": 365, "keep_1h_days": 3650}
        assert call("metrics.update", new) == old | new
        assert start_time() > before
        assert {name: daemon_config()[name] for name in new} == new
        wait_for_first_sample()
    finally:
        call("metrics.update", limits)
    assert call("metrics.config") == old


@pytest.mark.parametrize(
    "name,value",
    [
        ("keep_fine_days", 0),
        ("keep_fine_days", 31),
        ("keep_5m_days", 6),
        ("keep_5m_days", 366),
        ("keep_1h_days", 364),
        ("keep_1h_days", 3651),
    ],
)
def test_invalid_update(name, value):
    with pytest.raises(ValidationErrors) as error:
        call("metrics.update", {name: value})
    assert [e.attribute for e in error.value.errors] == [f"metrics_update.{name}"]


@pytest.mark.parametrize("role", ["METRICS_READ", "METRICS_WRITE", "REPORTING_READ", "READONLY_ADMIN"])
def test_read_roles(unprivileged_user_fixture, role):
    common_checks(unprivileged_user_fixture, "metrics.config", role, True, valid_role_exception=False)
    common_checks(unprivileged_user_fixture, "metrics.list", role, True, valid_role_exception=False)
    common_checks(
        unprivileged_user_fixture,
        "metrics.query",
        role,
        True,
        valid_role_exception=False,
        method_args=[cpu_query(int(time.time()))],
    )


@pytest.mark.parametrize("method", ["metrics.config", "metrics.list", "metrics.query"])
def test_read_without_role(unprivileged_user_fixture, method):
    common_checks(unprivileged_user_fixture, method, "DISK_READ", False)


@pytest.mark.parametrize("role,valid", [("METRICS_READ", True), ("REPORTING_READ", True), ("DISK_READ", False)])
def test_live_roles(role, valid):
    with unprivileged_user_client([role]) as c:
        name = 'metrics.live:{"collector": "cpu", "fields": ["idle"]}'
        if valid:
            c.subscribe(name, lambda *args, **kwargs: None)
        else:
            with pytest.raises(CallError) as error:
                c.subscribe(name, lambda *args, **kwargs: None)
            assert error.value.errno == errno.EACCES


@pytest.mark.parametrize(
    "role,valid",
    [("METRICS_WRITE", True), ("REPORTING_WRITE", True), ("METRICS_READ", False), ("REPORTING_READ", False)],
)
def test_write_roles(unprivileged_user_fixture, role, valid):
    common_checks(
        unprivileged_user_fixture, "metrics.update", role, valid, valid_role_exception=False, method_args=[{}]
    )


def test_history_survives_a_system_dataset_move():
    assert call("systemdataset.config")["pool"] == pool
    fields = [field["name"] for field in collectors()["cpu"]["fields"] if field["kind"] == "total"]
    query = cpu_query(newest_sample(), fields=fields)
    history = call("metrics.query", query)
    assert history["step"] == 5

    try:
        for target in (call("boot.pool_name"), pool):
            before = start_time()
            with running_queries() as errors:
                call("systemdataset.update", {"pool": target}, job=True)
            # The queries stop during the move, because an open database would keep the old dataset busy.
            assert errors
            assert {(type(error), error.errno) for error in errors} == {(CallError, errno.EBUSY)}
            assert call("filesystem.statfs", DIRECTORY)["source"] == f"{target}/.system/metrics"
            assert call("service.started", SERVICE)
            # A daemon that still has the old dataset open did not start again, or its samples are not in this database.
            assert start_time() > before
            wait_for_first_sample()
            assert call("metrics.query", query) == history
            # The daemon commits once a minute and when it stops, so its last commit is in the last step of the copy
            assert longest_gap(int(time.time()) - 120) < 30
    finally:
        if call("systemdataset.config")["pool"] != pool:
            call("systemdataset.update", {"pool": pool}, job=True)
