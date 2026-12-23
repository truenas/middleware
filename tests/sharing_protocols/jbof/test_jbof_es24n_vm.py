"""Add and remove an ES24N shelf against a fake shelf running in a VM on the system under test.

Requirements, and what the fixtures build: README.md in this directory.
"""

import json
import textwrap
import time

import pytest

from middlewared.test.integration.assets.es24n import es24n_shelves
from middlewared.test.integration.utils import call, mock, ssh
from middlewared.test.integration.utils.pytest import non_ha_test

# The shelf VM fixture supports a single node only.
pytestmark = [non_ha_test, pytest.mark.timeout(1200)]

# What jbof.hardwire_shelf configures on a fabric link.
FABRIC_PREFIXLEN = 30
FABRIC_MTU = 5000


@pytest.fixture(scope="module")
def shelf(rdma_peer_image):
    with es24n_shelves(rdma_peer_image) as [shelf]:
        yield shelf


@pytest.fixture(scope="module")
def jbof(shelf):
    # VMs are not TrueNAS hardware: without these, jbof.create refuses the shelf and enclosure2.query
    # returns nothing. An interrupted run leaves its mocks in place, and mocking again would fail.
    for method in ("jbof.licensed", "truenas.is_ix_hardware"):
        call("test.remove_mock", method, None)
    with mock("jbof.licensed", return_value=1), mock("truenas.is_ix_hardware", return_value=True):
        entry = call("jbof.create", {"description": "Fake ES24N", **shelf.credentials()})
        try:
            yield entry
        finally:
            if call("jbof.query", [["id", "=", entry["id"]]]):
                call("jbof.delete", entry["id"])


def host_fabric_controllers():
    """The NVMe-oF RDMA controllers on the system under test, {NQN: (serial, traddr)}."""
    script = textwrap.dedent("""\
        import json, os
        result = {}
        with os.scandir("/sys/class/nvme") as controllers:
            for c in controllers:
                read = lambda name: open(f"{c.path}/{name}").read().strip()
                if read("transport") == "rdma" and read("subsysnqn") != "nqn.2014-08.org.nvmexpress.discovery":
                    address = dict(item.split("=", 1) for item in read("address").split(","))
                    result[read("subsysnqn")] = [read("serial"), address["traddr"]]
        print(json.dumps(result))
    """)
    return {nqn: tuple(value) for nqn, value in json.loads(ssh(f"python3 - <<'EOF'\n{script}EOF")).items()}


def host_fabric_controller_states():
    """The state of every NVMe-oF RDMA controller on the system under test, including discovery ones."""
    return ssh(
        "sh -c 'for c in /sys/class/nvme/*; do [ \"$(cat $c/transport)\" = rdma ] && cat $c/state; done; true'"
    ).split()


def es24n_enclosures():
    return [enclosure for enclosure in call("enclosure2.query") if enclosure["model"] == "ES24N"]


def test_create_records_shelf(jbof, shelf):
    assert jbof["uuid"] == shelf.uuid
    assert jbof["mgmt_ip1"] == shelf.mgmt_ip1
    # jbof.create finds the second IOM's address itself.
    assert jbof["mgmt_ip2"] == shelf.mgmt_ip2


def test_create_wires_fabric_link(jbof, shelf):
    [link] = shelf.links
    [interface] = call("rdma.interface.query")
    assert interface["ifname"] == link["rdma"]
    assert interface["prefixlen"] == FABRIC_PREFIXLEN
    assert interface["mtu"] == FABRIC_MTU
    # The shelf end of the link is the other usable address of the /30.
    [shelf_address] = shelf.fabric_addresses()[link["guest_netdev"]]
    shelf_ip, shelf_prefixlen = shelf_address.split("/")
    assert int(shelf_prefixlen) == FABRIC_PREFIXLEN
    assert interface["address"].rsplit(".", 1)[0] == shelf_ip.rsplit(".", 1)[0]
    assert interface["address"] != shelf_ip


def test_create_connects_drives(jbof, shelf):
    exported, ports = shelf.exported()
    assert set(exported) == {shelf.nqn(slot) for slot in range(1, 5)}
    [port] = ports
    assert host_fabric_controllers() == {nqn: (serial, port) for nqn, serial in exported.items()}


def test_enclosure_maps_slots(jbof, shelf):
    [enclosure] = es24n_enclosures()
    assert enclosure["id"] == shelf.uuid
    populated = {
        int(number): slot["dev"] for number, slot in enclosure["elements"]["Array Device Slot"].items() if slot["dev"]
    }
    assert set(populated) == {1, 2, 3, 4}
    for number, dev in populated.items():
        assert ssh(f"cat /sys/block/{dev}/device/subsysnqn").strip() == shelf.nqn(number)


@pytest.fixture(scope="module")
def reset_shelf(jbof, shelf):
    """The shelf after a config reset, set up again as it was (same IPs, user and password), before
    jbof.reapply_config is run. Yields the UUID stored for the JBOF, which the shelf no longer reports.

    An enclosure label is set first, to check that it stays with the shelf.
    """
    stored_uuid = jbof["uuid"]
    call("enclosure.label.set", stored_uuid, "Fake ES24N, rack 4")
    password = shelf.password
    shelf.reset()
    shelf.control("POST", "/password", {"password": password})
    assert shelf.uuid != stored_uuid

    # In the field, a reset shelf is set up again before anyone runs jbof.reapply_config, and by then
    # the host has noticed that the connections to it are gone. Wait for that (keep-alive timeouts).
    deadline = time.monotonic() + 120
    while "live" in (states := host_fabric_controller_states()):
        assert time.monotonic() < deadline, f"the host still has live connections to the reset shelf: {states}"
        time.sleep(5)
    yield stored_uuid


def jbof_alerts():
    # The JBOF alert source applies to TrueNAS hardware only, which the jbof fixture mocks.
    return call("alert.run_source", "JBOF")


def test_reset_shelf_keeps_enclosure(jbof, shelf, reset_shelf):
    """Until the configuration is reapplied, the shelf keeps its enclosure id and label."""
    [enclosure] = es24n_enclosures()
    assert enclosure["id"] == reset_shelf
    assert enclosure["dmi"] == shelf.uuid
    assert enclosure["label"] == "Fake ES24N, rack 4"


def test_reset_shelf_raises_uuid_mismatch(jbof, shelf, reset_shelf):
    """The JBOF alert reports the new UUID, not a communication failure."""
    [alert] = jbof_alerts()
    assert alert["klass"] == "JBOFUUIDMismatch"
    assert alert["args"]["reported"] == shelf.uuid
    assert alert["args"]["configured"] == reset_shelf


def test_reapply_config_adopts_new_uuid(jbof, shelf, reset_shelf):
    """jbof.reapply_config stores the new UUID, rewires the shelf and reconnects its drives."""
    call("jbof.reapply_config")
    [entry] = call("jbof.query")
    assert entry["uuid"] == shelf.uuid

    exported, [port] = shelf.exported()
    assert set(exported) == {shelf.nqn(slot) for slot in range(1, 5)}
    assert host_fabric_controllers() == {nqn: (serial, port) for nqn, serial in exported.items()}

    [enclosure] = es24n_enclosures()
    assert enclosure["id"] == enclosure["dmi"] == shelf.uuid
    assert enclosure["label"] == "Fake ES24N, rack 4"
    populated = {
        int(number): slot["dev"] for number, slot in enclosure["elements"]["Array Device Slot"].items() if slot["dev"]
    }
    assert set(populated) == {1, 2, 3, 4}

    assert jbof_alerts() == []


def test_delete_unwires_shelf(jbof, shelf):
    call("jbof.delete", jbof["id"])
    assert call("jbof.query") == []
    assert call("rdma.interface.query") == []
    assert host_fabric_controllers() == {}
    assert es24n_enclosures() == []
    # The shelf's fabric port is back to DHCP, so the guest exports nothing.
    assert shelf.fabric_addresses() == {link["guest_netdev"]: [] for link in shelf.links}
    assert shelf.exported()[1] == []


def test_shelf_control_reaches_guest(shelf):
    """The control endpoint's changes reach the guest's NVMe-oF target and Redfish service."""
    old_uuid = shelf.uuid
    state = shelf.replace(serial="FAKE000000999A0A")
    assert shelf.serial == "FAKE000000999A0A"
    assert shelf.uuid == state["uuid"] != old_uuid
    assert set(shelf.exported()[0]) == {shelf.nqn(slot) for slot in range(1, 5)}
    root = json.loads(ssh(f"curl -ksf https://{shelf.mgmt_ip1}/redfish/v1"))
    assert root["UUID"] == shelf.uuid


def test_shelf_recovers_from_failed_apply(shelf):
    """A change the guest can't apply is reported, and a later change rebuilds the target."""
    # nvmet rejects serials over 20 characters.
    with pytest.raises(AssertionError, match="500"):
        shelf.control("POST", "/drives/insert", {"slot": 7, "serial": "X" * 30})
    shelf.control("POST", "/drives/remove", {"slot": 7})
    assert set(shelf.exported()[0]) == {shelf.nqn(slot) for slot in range(1, 5)}
