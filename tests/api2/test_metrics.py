# Why SSH: the tests compare the answers of the API with the database, the configuration file and the start time of the
# daemon, and they need writes on a disk.
from contextlib import contextmanager
import errno
import json
import threading
import time

import pytest

from middlewared.service_exception import CallError, ValidationErrors
from middlewared.test.integration.assets.roles import common_checks
from middlewared.test.integration.utils import call, client, poll, pool, ssh

SERVICE = "truenas_metrics"
DIRECTORY = "/var/db/system/metrics"
# The address of the HA link on each controller. A system without HA has none of them.
HA_LINK = {"169.254.10.1": "A", "169.254.10.2": "B"}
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


def test_service_control():
    assert call("service.started", SERVICE)

    assert call("service.control", "STOP", SERVICE, job=True)
    try:
        assert not call("service.started", SERVICE)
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

    for name, collector in found.items():
        assert collector["interval"] == 5
        columns = {row.split("|")[1] for row in sql(f"PRAGMA table_info({name}_5m)")}
        assert {field["name"] for field in collector["fields"]} == columns - {"ts", "entity_id"}


def test_query_gives_the_stored_values():
    end = newest_sample()
    result = call("metrics.query", cpu_query(end, entities=["cpu"]))
    series = result["entities"][0]["fields"]
    answer = [
        "|".join(map(str, row))
        for row in zip(result["ts"], series["user"], series["system"], series["idle"])
        if None not in row
    ]

    assert result["step"] == 5
    assert answer == sql(
        "SELECT ts, user, system, idle FROM cpu_5s JOIN entities USING (entity_id) "
        f"WHERE kind = 'cpu' AND key = 'cpu' AND ts BETWEEN {end - 600} AND {end} ORDER BY ts"
    )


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
    topology = call("pool.query", [["name", "=", pool]], {"get": True})["topology"]
    names = [device["disk"] for device in call("pool.flatten_topology", topology) if device["type"] == "DISK"]
    keys = [entity["key"] for entity in collectors()["disk"]["entities"] if entity["name"] in names]
    assert len(keys) == len(names)

    file = f"/mnt/{pool}/test_metrics"
    restart()
    start = newest_sample()
    try:
        ssh(f"dd if=/dev/urandom of={file} bs=1M count=200 conv=fsync")
        restart()
    finally:
        ssh(f"rm -f {file}")
    end = newest_sample()

    query = {"collector": "disk", "entities": keys, "fields": ["wr_sectors"], "start": start, "end": end}
    result = call("metrics.query", query)
    written = [entity["fields"]["wr_sectors"][-1] - entity["fields"]["wr_sectors"][0] for entity in result["entities"]]
    assert sum(written) * 512 >= 200 * MIB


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
    finally:
        if call("systemdataset.config")["pool"] != pool:
            call("systemdataset.update", {"pool": pool}, job=True)
