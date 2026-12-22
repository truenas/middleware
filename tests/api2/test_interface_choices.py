import pytest

from middlewared.test.integration.assets.interface import configured_interface, created_interface, dummy_interfaces
from middlewared.test.integration.utils import call, non_ha_test

pytestmark = non_ha_test


@pytest.fixture(scope="module")
def topology():
    with dummy_interfaces("dummy0", "dummy1", "dummy2", "dummy3", "dummy4"):
        with configured_interface(
            "dummy0",
            {"description": "first dummy", "aliases": [{"type": "INET", "address": "10.200.0.1", "netmask": 24}]},
        ):
            with created_interface(
                {"type": "VLAN", "name": "vlan100", "vlan_parent_interface": "dummy0", "vlan_tag": 100}
            ):
                with created_interface(
                    {"type": "LINK_AGGREGATION", "lag_protocol": "LACP", "lag_ports": ["dummy1", "dummy2"]}
                ):
                    with created_interface({"type": "BRIDGE", "bridge_members": ["dummy3"]}):
                        yield


def test_unused_dummy_is_offered_everywhere(topology):
    assert "dummy4" in call("interface.choices")
    assert "dummy4" in call("interface.lag_ports_choices", None)
    assert "dummy4" in call("interface.bridge_members_choices", None)
    assert "dummy4" in call("interface.vlan_parent_interface_choices")


def test_choices_describe_interfaces(topology):
    choices = call("interface.choices")
    assert choices["dummy0"] == "dummy0: first dummy"
    assert choices["vlan100"] == "vlan100"
    assert "dummy1" not in choices
    assert "dummy3" not in choices


def test_choices_options_include_ports_and_members(topology):
    choices = call("interface.choices", {"lag_ports": True, "bridge_members": True, "exclude_types": ["VLAN"]})
    assert {"dummy1", "dummy2", "dummy3"} <= set(choices)
    assert "vlan100" not in choices


def test_lag_ports_choices_exclude_used_interfaces(topology):
    assert set(call("interface.lag_ports_choices", None)).isdisjoint(
        {"dummy0", "dummy1", "dummy2", "dummy3", "vlan100", "br0"}
    )
    assert set(call("interface.lag_ports_choices", "bond0")) >= {"dummy1", "dummy2"}


def test_bridge_members_choices_exclude_used_interfaces(topology):
    assert set(call("interface.bridge_members_choices", None)).isdisjoint({"dummy1", "dummy2", "dummy3", "br0"})
    assert set(call("interface.bridge_members_choices", "br0")) >= {"dummy3"}


def test_vlan_parent_interface_choices_exclude_bridges_and_vlans(topology):
    choices = set(call("interface.vlan_parent_interface_choices"))
    assert choices.isdisjoint({"br0", "vlan100"})
    assert choices >= {"dummy0", "bond0", "dummy4"}
