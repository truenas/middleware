import pytest

from auto_config import interface
from middlewared.service_exception import ValidationErrors
from middlewared.test.integration.assets.interface import commit_and_checkin, created_interface, dummy_interfaces
from middlewared.test.integration.utils import call, non_ha_test, ssh

pytestmark = non_ha_test


@pytest.fixture(scope="module")
def bond():
    with dummy_interfaces("dummy1", "dummy2", "dummy3"):
        with created_interface(
            {
                "type": "LINK_AGGREGATION",
                "lag_protocol": "LACP",
                "lag_ports": ["dummy1", "dummy2"],
                "xmit_hash_policy": "LAYER3+4",
                "lacpdu_rate": "FAST",
                "aliases": [{"type": "INET", "address": "10.200.2.1", "netmask": 24}],
            }
        ) as entry:
            yield entry


def test_bond_is_created(bond):
    assert bond["name"] == "bond0"
    entry = call("interface.query", [["name", "=", "bond0"]], {"get": True})
    assert entry["type"] == "LINK_AGGREGATION"
    assert entry["lag_protocol"] == "LACP"
    assert entry["lag_ports"] == ["dummy1", "dummy2"]
    assert entry["xmit_hash_policy"] == "LAYER3+4"
    assert entry["lacpdu_rate"] == "FAST"
    assert {a["address"] for a in entry["state"]["aliases"]} >= {"10.200.2.1"}
    detail = ssh("ip -d link show bond0")
    assert "mode 802.3ad" in detail
    assert "xmit_hash_policy layer3+4" in detail
    assert "lacp_rate fast" in detail
    assert "master bond0" in ssh("ip link show dummy1")
    assert "master bond0" in ssh("ip link show dummy2")


@pytest.mark.parametrize(
    "payload,message",
    [
        (
            {"type": "BRIDGE", "bridge_members": ["dummy1"]},
            "interface_create.bridge_members.0: Interface dummy1 is currently in use by bond0.",
        ),
        (
            {"type": "LINK_AGGREGATION", "lag_protocol": "FAILOVER", "lag_ports": ["dummy1"]},
            "interface_create.lag_ports.0: Interface dummy1 is currently in use by bond0.",
        ),
        (
            {"type": "VLAN", "vlan_parent_interface": "dummy1", "vlan_tag": 5},
            "interface_create.vlan_parent_interface: Interface dummy1 is currently in use by bond0.",
        ),
        (
            {"type": "LINK_AGGREGATION", "lag_protocol": "FAILOVER", "lag_ports": ["nope0"]},
            'interface_create.lag_ports.0: "nope0" is not a valid interface.',
        ),
        (
            {"type": "LINK_AGGREGATION", "lag_protocol": "FAILOVER", "lag_ports": [interface]},
            f"interface_create.lag_ports.0: Interface {interface} is currently in use",
        ),
        (
            {"type": "LINK_AGGREGATION", "lag_protocol": "FAILOVER", "lag_ports": []},
            "interface_create.lag_ports: This field cannot be empty.",
        ),
        (
            {"type": "LINK_AGGREGATION", "lag_protocol": "ROUNDROBIN", "lag_ports": ["dummy3"]},
            "interface_create.lag_protocol: TrueNAS SCALE does not support LAG protocol ROUNDROBIN",
        ),
        (
            {"type": "LINK_AGGREGATION", "name": "lagg0", "lag_protocol": "FAILOVER", "lag_ports": ["dummy3"]},
            'interface_create.name: Link aggregation interface must start with "bond" followed by an unique number.',
        ),
    ],
)
def test_create_rejects(bond, payload, message):
    with pytest.raises(ValidationErrors) as e:
        call("interface.create", payload)
    assert str(e.value) == f"[EINVAL] {message}\n"
    assert call("interface.has_pending_changes") is False


@pytest.mark.parametrize(
    "payload,message",
    [
        (
            {"aliases": [{"type": "INET", "address": "10.201.0.1", "netmask": 24}]},
            "interface_update.aliases: Interface in use by bond0. Active node IP address cannot be changed.",
        ),
        ({"mtu": 1400}, "interface_update.mtu: Interface in use by bond0. MTU cannot be changed."),
        ({"ipv4_dhcp": True}, "interface_update.ipv4_dhcp: Interface in use by bond0. DHCP cannot be changed."),
        (
            {"ipv6_auto": True},
            "interface_update.ipv6_auto: Interface in use by bond0. Autoconfig for IPv6 cannot be changed.",
        ),
    ],
)
def test_update_of_a_port_rejects(bond, payload, message):
    with pytest.raises(ValidationErrors) as e:
        call("interface.update", "dummy1", payload)
    assert message in str(e.value)
    assert call("interface.has_pending_changes") is False


def test_update_changes_ports_and_mtu(bond):
    call("interface.update", "bond0", {"lag_ports": ["dummy1"], "mtu": 1400})
    commit_and_checkin()
    assert call("interface.query", [["name", "=", "bond0"]], {"get": True})["lag_ports"] == ["dummy1"]
    assert "master bond0" in ssh("ip link show dummy1")
    assert "master bond0" not in ssh("ip link show dummy2")
    assert "mtu 1400" in ssh("ip link show bond0")
    assert "dummy2" in call("interface.lag_ports_choices", None)


def test_delete_releases_the_ports(bond):
    call("interface.delete", "bond0")
    commit_and_checkin()
    assert call("interface.query", [["name", "=", "bond0"]]) == []
    assert "bond0" not in ssh("ip -br link")
    assert "master" not in ssh("ip link show dummy1")
    assert set(call("interface.lag_ports_choices", None)) >= {"dummy1", "dummy2"}
