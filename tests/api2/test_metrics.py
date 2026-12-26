# Why SSH: the API has no call that reads the history, the configuration file of the daemon or its start time.
import json

from middlewared.test.integration.utils import call, poll, pool, ssh

SERVICE = "truenas_metrics"
DIRECTORY = "/var/db/system/metrics"
# The address of the HA link on each controller. A system without HA has none of them.
HA_LINK = {"169.254.10.1": "A", "169.254.10.2": "B"}


def sql(query):
    return ssh(f'sqlite3 -readonly {DIRECTORY}/metrics.db "{query}"').splitlines()


def newest_sample():
    return int(sql("SELECT max(ts) FROM cpu_5s")[0])


def start_time():
    return int(ssh(f"systemctl show -p ExecMainStartTimestamp --value --timestamp=unix {SERVICE}").strip().lstrip("@"))


def wait_for_first_sample():
    # The daemon commits the first sample after its start, and then only once a minute.
    started = start_time()
    poll(newest_sample, condition=lambda ts: ts > started, timeout=30, message=f"{SERVICE} does not record")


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
    assert call("service.control", "RESTART", SERVICE, job=True)
    assert call("service.started", SERVICE)
    assert start_time() > before
    wait_for_first_sample()


def test_config_file():
    config = json.loads(ssh("cat /etc/truenas_metrics.json"))
    links = [
        (HA_LINK[address["local"]], interface["ifname"])
        for interface in json.loads(ssh("ip -j -4 addr"))
        for address in interface["addr_info"]
        if address["local"] in HA_LINK
    ]
    recorded = sql("SELECT name FROM entities WHERE kind = 'net'")

    assert any(recorded)
    if links:
        [(controller, ha_link)] = links
        assert config["controller"] == controller
        assert ha_link in config["ignore_interfaces"]
        assert ha_link not in recorded
    else:
        assert config["controller"] == ""


def test_history_survives_a_system_dataset_move():
    assert call("systemdataset.config")["pool"] == pool
    end = newest_sample()
    query = f"SELECT * FROM cpu_5s WHERE ts BETWEEN {end - 600} AND {end} ORDER BY ts, entity_id"
    history = sql(query)
    assert history

    try:
        for target in (call("boot.pool_name"), pool):
            before = start_time()
            call("systemdataset.update", {"pool": target}, job=True)
            assert call("filesystem.statfs", DIRECTORY)["source"] == f"{target}/.system/metrics"
            assert call("service.started", SERVICE)
            # A daemon that still has the old dataset open did not start again, or its samples are not in this database.
            assert start_time() > before
            wait_for_first_sample()
            assert sql(query) == history
    finally:
        if call("systemdataset.config")["pool"] != pool:
            call("systemdataset.update", {"pool": pool}, job=True)
