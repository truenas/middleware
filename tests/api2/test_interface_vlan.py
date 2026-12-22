import pytest

from auto_config import interface
from middlewared.service_exception import ValidationErrors
from middlewared.test.integration.assets.interface import (
    commit_and_checkin,
    configured_interface,
    created_interface,
    dummy_interfaces,
)
from middlewared.test.integration.utils import call, non_ha_test, ssh

pytestmark = non_ha_test


@pytest.fixture(scope="module")
def vlan():
    with dummy_interfaces("dummy0"):
        with configured_interface(
            "dummy0",
            {"mtu": 9000, "aliases": [{"type": "INET", "address": "10.200.0.1", "netmask": 24}]},
        ):
            with created_interface(
                {
                    "type": "VLAN",
                    "name": "vlan100",
                    "vlan_parent_interface": "dummy0",
                    "vlan_tag": 100,
                    "vlan_pcp": 3,
                    "mtu": 9000,
                    "aliases": [{"type": "INET", "address": "10.200.100.1", "netmask": 24}],
                }
            ) as entry:
                yield entry


def test_vlan_is_created(vlan):
    assert vlan["name"] == "vlan100"
    assert vlan["type"] == "VLAN"
    entry = call("interface.query", [["name", "=", "vlan100"]], {"get": True})
    assert entry["vlan_parent_interface"] == "dummy0"
    assert entry["vlan_tag"] == 100
    assert entry["vlan_pcp"] == 3
    assert entry["state"]["mtu"] == 9000
    assert {a["address"] for a in entry["state"]["aliases"]} >= {"10.200.100.1"}
    assert "vlan protocol 802.1Q id 100" in ssh("ip -d link show vlan100")


@pytest.mark.parametrize(
    "payload,message",
    [
        (
            {"type": "VLAN", "vlan_parent_interface": "nope0", "vlan_tag": 5},
            "interface_create.vlan_parent_interface: Not a valid interface.",
        ),
        (
            {"type": "VLAN", "vlan_parent_interface": interface, "vlan_tag": 5, "mtu": 9000},
            "interface_create.mtu: VLAN MTU cannot be bigger than parent interface.",
        ),
        (
            {"type": "VLAN", "name": "vlan100", "vlan_parent_interface": "dummy0", "vlan_tag": 5},
            "interface_create.name: Interface name is already in use.",
        ),
        (
            {"type": "VLAN", "name": "vl5", "vlan_parent_interface": "dummy0", "vlan_tag": 5},
            'interface_create.name: VLAN interface must start with "vlan" followed by an unique number.',
        ),
        (
            {"type": "LINK_AGGREGATION", "lag_protocol": "FAILOVER", "lag_ports": ["vlan100"]},
            "interface_create.lag_ports.0: VLAN interfaces are not allowed.",
        ),
        (
            {"type": "LINK_AGGREGATION", "lag_protocol": "FAILOVER", "lag_ports": ["dummy0"]},
            "interface_create.lag_ports.0: Interface dummy0 is currently in use by vlan100.",
        ),
    ],
)
def test_create_rejects(vlan, payload, message):
    with pytest.raises(ValidationErrors) as e:
        call("interface.create", payload)
    assert str(e.value) == f"[EINVAL] {message}\n"
    assert call("interface.has_pending_changes") is False


def test_delete_rejects_the_parent(vlan):
    with pytest.raises(ValidationErrors) as e:
        call("interface.delete", "dummy0")
    assert "interface.delete: The following VLANs depend on this interface: vlan100" in str(e.value)
    assert call("interface.has_pending_changes") is False


def test_update_rejects_mtu_bigger_than_parent(vlan):
    with pytest.raises(ValidationErrors) as e:
        call("interface.update", "vlan100", {"mtu": 9001})
    assert str(e.value) == "[EINVAL] interface_update.mtu: VLAN MTU cannot be bigger than parent interface.\n"
    assert call("interface.has_pending_changes") is False


def test_update_changes_the_tag(vlan):
    call("interface.update", "vlan100", {"vlan_tag": 200})
    commit_and_checkin()
    assert call("interface.query", [["name", "=", "vlan100"]], {"get": True})["vlan_tag"] == 200
    assert "vlan protocol 802.1Q id 200" in ssh("ip -d link show vlan100")


def test_delete_removes_the_link(vlan):
    call("interface.delete", "vlan100")
    commit_and_checkin()
    assert call("interface.query", [["name", "=", "vlan100"]]) == []
    assert "vlan100" not in ssh("ip -br link")
    assert "10.200.0.1" in ssh("ip -4 addr show dummy0")
