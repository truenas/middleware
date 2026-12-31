# Why SSH: the containers of the tests need a load, and the container.nsenter command runs on the host.
from contextlib import contextmanager
import errno
import queue
import time

import pytest

from middlewared.service_exception import CallError
from middlewared.test.integration.assets.account import unprivileged_user_client
from middlewared.test.integration.assets.container import ALPINE_IMAGE_NAME, container, nsenter, resolve_image
from middlewared.test.integration.utils import call, client, ssh

# The web UI reads some of these, and customer scripts can read all of them
VALUES = {
    "cpu": {"cpu_user_percentage", "cpu_system_percentage"},
    "mem_usage": {"mem_usage_ram_mib", "mem_usage_swap_mib"},
    "io": {"io_read_kib_s", "io_write_kib_s"},
    "serviced_ops": {"serviced_ops_read_operations_s", "serviced_ops_write_operations_s"},
    "pids_current": {"pids_current_pids_pids"},
    "io_full_pressure": {"io_full_pressure_full_60_percentage"},
}


@contextmanager
def live():
    """Subscribe to container.metrics and give the function that returns the next event with its arrival."""
    events = queue.Queue()
    with client() as c:
        c.subscribe(
            "container.metrics",
            lambda event_type, **message: events.put((time.monotonic(), message["fields"])),
            sync=True,
        )
        yield lambda: events.get(timeout=30)


def events_until(next_event, end, before):
    """Return the seconds and the fields of each event until a time."""
    result = []
    while before < end:
        arrival, fields = next_event()
        result.append((arrival - before, fields))
        before = arrival
    return result


@pytest.fixture(scope="module")
def instance():
    with container(resolve_image(ALPINE_IMAGE_NAME), start=True, name="test-container-metrics") as instance:
        yield instance


def test_groups_and_names(instance):
    with live() as next_event:
        _, fields = next_event()
    running = {str(row["id"]) for row in call("container.query") if row["status"]["state"] == "RUNNING"}

    assert fields.keys() == running
    assert str(instance["id"]) in running
    for values in fields.values():
        assert {group: set(value) for group, value in values.items()} == VALUES


def test_writes(instance):
    key = str(instance["id"])
    with live() as next_event:
        before, _ = next_event()
        ssh(nsenter(instance, "dd if=/dev/urandom of=/test bs=1M count=100 conv=fsync"))
        events = events_until(next_event, time.monotonic(), before)

    written = sum(seconds * fields[key]["io"]["io_write_kib_s"] for seconds, fields in events) / 1024
    assert written == pytest.approx(100, rel=0.15)
    assert sum(fields[key]["serviced_ops"]["serviced_ops_write_operations_s"] for _, fields in events) > 0


def test_busy_cpu(instance):
    key = str(instance["id"])
    with live() as next_event:
        before, _ = next_event()
        ssh(nsenter(instance, "timeout 6 sh -c 'while :; do :; done'"), check=False)
        events = events_until(next_event, time.monotonic(), before)

    # This is one thread, so it has about 100 percent for 6 seconds
    busy = sum(seconds * sum(fields[key]["cpu"].values()) for seconds, fields in events) / 100
    assert 4 < busy < 8


def test_memory_and_processes(instance):
    key = str(instance["id"])
    with live() as next_event:
        _, first = next_event()
        ssh(nsenter(instance, "mount -t tmpfs none /mnt && dd if=/dev/zero of=/mnt/file bs=1M count=50"))
        try:
            now = time.monotonic()
            while (event := next_event())[0] < now + 2:
                pass
        finally:
            ssh(nsenter(instance, "umount /mnt"))
    before, after = first[key]["mem_usage"], event[1][key]["mem_usage"]

    # A tmpfs is memory in use, although the kernel counts it as files
    assert after["mem_usage_ram_mib"] - before["mem_usage_ram_mib"] == pytest.approx(50, abs=10)
    assert after["mem_usage_swap_mib"] == 0
    assert 0 < event[1][key]["pids_current"]["pids_current_pids_pids"] < 100


def test_stop_and_start(instance):
    key = str(instance["id"])
    with live() as next_event:
        assert key in next_event()[1]
        call("container.stop", instance["id"], {"force": True}, job=True)
        now = time.monotonic()
        while (event := next_event())[0] < now + 1:
            pass
        assert key not in event[1]

        call("container.start", instance["id"])
        end = time.monotonic() + 15
        while key not in (values := next_event()[1]):
            assert time.monotonic() < end
    # The totals of the new cgroup do not give a peak
    assert values[key]["cpu"]["cpu_user_percentage"] < 1000


@pytest.mark.parametrize("role,valid", [("CONTAINER_READ", True), ("REPORTING_READ", False)])
def test_roles(role, valid):
    with unprivileged_user_client([role]) as c:
        if valid:
            c.subscribe("container.metrics", lambda *args, **kwargs: None)
        else:
            with pytest.raises(CallError) as error:
                c.subscribe("container.metrics", lambda *args, **kwargs: None)
            assert error.value.errno == errno.EACCES
