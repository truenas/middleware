import pytest

from middlewared.service_exception import ValidationErrors
from middlewared.test.integration.assets.interface import commit_and_checkin, created_interface, dummy_interfaces
from middlewared.test.integration.utils import call, non_ha_test, ssh

pytestmark = non_ha_test


@pytest.fixture(scope="module")
def bridge():
    with dummy_interfaces("dummy2", "dummy3"):
        with created_interface(
            {
                "type": "BRIDGE",
                "bridge_members": ["dummy3"],
                "stp": False,
                "enable_learning": False,
                "aliases": [{"type": "INET", "address": "10.200.3.1", "netmask": 24}],
            }
        ) as entry:
            yield entry


def test_bridge_is_created(bridge):
    assert bridge["name"] == "br0"
    entry = call("interface.query", [["name", "=", "br0"]], {"get": True})
    assert entry["type"] == "BRIDGE"
    assert entry["bridge_members"] == ["dummy3"]
    assert entry["stp"] is False
    assert entry["enable_learning"] is False
    assert {a["address"] for a in entry["state"]["aliases"]} >= {"10.200.3.1"}
    assert "master br0" in ssh("ip link show dummy3")
    assert "stp_state 0" in ssh("ip -d link show br0")


@pytest.mark.parametrize(
    "payload,message",
    [
        (
            {"type": "BRIDGE", "bridge_members": ["nope0"]},
            "interface_create.bridge_members.0: Not a valid interface.",
        ),
        (
            {"type": "BRIDGE", "bridge_members": ["dummy3"]},
            "interface_create.bridge_members.0: Interface dummy3 is currently in use by br0.",
        ),
        (
            {"type": "BRIDGE", "name": "bridge0", "bridge_members": []},
            'interface_create.name: Bridge interface must start with "br" followed by an unique number.',
        ),
        (
            {"type": "LINK_AGGREGATION", "lag_protocol": "FAILOVER", "lag_ports": ["dummy3"]},
            "interface_create.lag_ports.0: Interface dummy3 is currently in use by br0.",
        ),
        (
            {"type": "LINK_AGGREGATION", "lag_protocol": "FAILOVER", "lag_ports": ["br0"]},
            "interface_create.lag_ports.0: Bridge interfaces are not allowed.",
        ),
        (
            {"type": "VLAN", "vlan_parent_interface": "br0", "vlan_tag": 5},
            "interface_create.vlan_parent_interface: Bridge interfaces are not allowed.",
        ),
    ],
)
def test_create_rejects(bridge, payload, message):
    with pytest.raises(ValidationErrors) as e:
        call("interface.create", payload)
    assert str(e.value) == f"[EINVAL] {message}\n"
    assert call("interface.has_pending_changes") is False


def test_update_changes_members_and_stp(bridge):
    call("interface.update", "br0", {"bridge_members": ["dummy3", "dummy2"], "stp": True})
    commit_and_checkin()
    entry = call("interface.query", [["name", "=", "br0"]], {"get": True})
    assert entry["bridge_members"] == ["dummy3", "dummy2"]
    assert entry["stp"] is True
    assert "master br0" in ssh("ip link show dummy2")
    assert "stp_state 1" in ssh("ip -d link show br0")


def test_delete_releases_the_members(bridge):
    call("interface.delete", "br0")
    commit_and_checkin()
    assert call("interface.query", [["name", "=", "br0"]]) == []
    # The bridge for containers is truenasbr0, so compare whole names
    assert "br0" not in ssh("ip -br link").split()
    assert "master" not in ssh("ip link show dummy2")
    assert "master" not in ssh("ip link show dummy3")
    assert set(call("interface.bridge_members_choices", None)) >= {"dummy2", "dummy3"}
