# Why SSH: the server that gets the metrics must run on the system, because the system may not reach the one that runs
# the tests. The tests also compare the configuration file and the start time of the daemon.
from contextlib import contextmanager
import json

import pytest

from middlewared.service_exception import InstanceNotFound, ValidationErrors
from middlewared.test.integration.assets.roles import common_checks
from middlewared.test.integration.utils import call, poll, ssh

SERVICE = "truenas_metrics"
PORT = 42003
RECEIVED = "/tmp/test_metrics_exporters"
# Adds the data of each connection to a file, and then closes the connection
SERVER = f"""
import socket
with socket.create_server(("127.0.0.1", {PORT})) as server, open("{RECEIVED}", "wb", buffering=0) as file:
    while True:
        with server.accept()[0] as connection:
            data = b""
            while part := connection.recv(65536):
                data += part
            file.write(data)
"""


def start_time():
    return int(ssh(f"systemctl show -p ExecMainStartTimestampMonotonic --value {SERVICE}"))


def daemon_exporters():
    return json.loads(ssh("cat /etc/truenas_metrics.json"))["exporters"]


def received():
    """The values that the server got, by their path and time."""
    values = {}
    for line in ssh(f"cat {RECEIVED}").splitlines():
        path, value, ts = line.split()
        values.setdefault(path, {})[int(ts)] = int(value)
    return values


@contextmanager
def graphite_server():
    ssh(f"systemd-run --quiet --collect --unit=test-metrics-exporters python3 -c '{SERVER}'")
    try:
        yield
    finally:
        ssh(f"systemctl stop test-metrics-exporters; rm -f {RECEIVED}")


@contextmanager
def exporter(**kwargs):
    attributes = {
        "type": "GRAPHITE",
        "host": "127.0.0.1",
        "port": PORT,
        "namespace": "test nas",
        **kwargs.pop("attributes", {}),
    }
    entry = call("metrics.exporters.create", {"name": "test", "attributes": attributes, **kwargs})
    try:
        yield entry
    finally:
        call("metrics.exporters.delete", entry["id"])


def test_the_server_gets_the_values_of_the_history():
    with graphite_server(), exporter(interval=5, collectors=["cpu", "memory"]) as entry:
        assert entry["enabled"] is True
        assert entry["attributes"]["prefix"] == "truenas"
        assert daemon_exporters() == [
            {
                "type": "graphite",
                "name": "test",
                "interval": 5,
                "collectors": ["cpu", "memory"],
                "host": "127.0.0.1",
                "port": PORT,
                "prefix": "truenas",
                "namespace": "test nas",
            }
        ]
        path = "truenas.test_nas.cpu.cpu.idle"
        sent = poll(
            received,
            condition=lambda values: len(values.get(path, {})) > 5,
            timeout=60,
            interval=2,
            message="The server does not get the metrics",
        )

    assert {tuple(name.split(".")[:3]) for name in sent} == {
        ("truenas", "test_nas", "cpu"),
        ("truenas", "test_nas", "memory"),
    }
    times = sorted(sent[path])
    assert times == list(range(times[0], times[-1] + 1, 5))
    # The first totals are not sent, but gauges are
    assert min(sent["truenas.test_nas.memory.memory.mem_free"]) == times[0] - 5

    # The daemon commits the history when it stops, which the delete of the exporter does
    query = {"collector": "cpu", "entities": ["cpu"], "fields": ["idle", "user"], "start": times[0], "end": times[-1]}
    history = call("metrics.query", query)
    assert history["step"] == 5
    for field, values in history["entities"][0]["fields"].items():
        assert dict(zip(history["ts"], values)) == sent[f"truenas.test_nas.cpu.cpu.{field}"]


def test_only_changes_of_an_enabled_exporter_restart_the_daemon():
    before = start_time()
    with exporter(enabled=False) as entry:
        assert call("metrics.exporters.query", [["id", "=", entry["id"]]]) == [entry]
        assert daemon_exporters() == []
        entry = call("metrics.exporters.update", entry["id"], {"interval": 300})
        assert start_time() == before

        assert call("metrics.exporters.update", entry["id"], {"enabled": True}) == entry | {"enabled": True}
        after = start_time()
        assert after > before
        assert [settings["interval"] for settings in daemon_exporters()] == [300]
        # An update without a change
        call("metrics.exporters.update", entry["id"], {"enabled": True, "interval": 300})
        assert start_time() == after

        call("metrics.exporters.update", entry["id"], {"enabled": False})
        assert start_time() > after
        assert daemon_exporters() == []
    assert call("metrics.exporters.query") == []
    assert call("service.started", SERVICE)


def test_only_root_can_read_the_settings():
    with exporter():
        [row] = call("datastore.sql", "SELECT attributes FROM metrics_exporters")
        assert "127.0.0.1" not in row["attributes"]
        assert daemon_exporters()[0]["host"] == "127.0.0.1"
        assert ssh("stat -c '%a %U %G' /etc/truenas_metrics.json").split() == ["600", "root", "root"]


@pytest.mark.parametrize(
    "change,attribute",
    [
        ({"name": "test"}, "name"),
        ({"name": ""}, "name"),
        ({"interval": 35}, "interval"),
        ({"collectors": ["cpu", "unknown"]}, "collectors"),
        ({"attributes": {"type": "OTHER"}}, "attributes.type"),
        ({"attributes": {"port": 0}}, "attributes.port"),
        ({"attributes": {"namespace": ""}}, "attributes.namespace"),
    ],
)
def test_invalid_exporter(change, attribute):
    with exporter(enabled=False):
        with pytest.raises(ValidationErrors) as error:
            with exporter(**{"name": "other", "enabled": False, **change}):
                pass
    assert [e.attribute for e in error.value.errors] == [f"metrics_exporter_create.{attribute}"]


def test_update_and_delete_of_an_unknown_exporter():
    for method, args in (("update", [2**31, {}]), ("delete", [2**31])):
        with pytest.raises(InstanceNotFound):
            call(f"metrics.exporters.{method}", *args)


@pytest.mark.parametrize("role", ["METRICS_READ", "METRICS_WRITE", "REPORTING_READ", "READONLY_ADMIN"])
def test_read_roles(unprivileged_user_fixture, role):
    common_checks(unprivileged_user_fixture, "metrics.exporters.query", role, True, valid_role_exception=False)


@pytest.mark.parametrize("role,valid", [("METRICS_WRITE", True), ("REPORTING_WRITE", True), ("METRICS_READ", False)])
@pytest.mark.parametrize("method,args", [("create", [{}]), ("update", [2**31, {}]), ("delete", [2**31])])
def test_write_roles(unprivileged_user_fixture, method, args, role, valid):
    common_checks(unprivileged_user_fixture, f"metrics.exporters.{method}", role, valid, method_args=args)
