import pytest

from middlewared.service_exception import ValidationErrors
from middlewared.test.integration.assets.interface import commit_and_checkin, configured_interface, dummy_interfaces
from middlewared.test.integration.utils import call, non_ha_test, ssh

pytestmark = non_ha_test


@pytest.fixture(scope="module")
def dummy0():
    with dummy_interfaces("dummy0", "dummy1"):
        with configured_interface(
            "dummy0",
            {
                "ipv4_dhcp": False,
                "ipv6_auto": False,
                "mtu": 9000,
                "aliases": [
                    {"type": "INET", "address": "10.200.0.1", "netmask": 24},
                    {"type": "INET", "address": "10.200.1.1", "netmask": 24},
                    {"type": "INET6", "address": "fd00:200::1", "netmask": 64},
                ],
            },
        ) as entry:
            yield entry


@pytest.fixture
def dummy0_autoconfigured(dummy0):
    assert call("datastore.query", "network.interfaces", [["int_dhcp", "=", True]]) == [], (
        "run test_005_interface.py first"
    )
    assert call("datastore.query", "network.interfaces", [["int_ipv6auto", "=", True]]) == []
    call("interface.update", "dummy0", {"ipv4_dhcp": True, "ipv6_auto": True})
    try:
        yield
    finally:
        call("interface.rollback")
        assert call("interface.has_pending_changes") is False


def test_dummy_is_a_physical_interface(dummy0):
    assert dummy0["type"] == "PHYSICAL"
    assert dummy0["fake"] is False


def test_addresses_and_mtu_are_applied(dummy0):
    state = call("interface.query", [["name", "=", "dummy0"]], {"get": True})["state"]
    assert state["mtu"] == 9000
    assert {a["address"] for a in state["aliases"] if a["type"] != "LINK"} >= {
        "10.200.0.1",
        "10.200.1.1",
        "fd00:200::1",
    }
    assert "mtu 9000" in ssh("ip link show dummy0")


def test_update_rejects_overlapping_network(dummy0):
    with pytest.raises(ValidationErrors) as e:
        call("interface.update", "dummy1", {"aliases": [{"type": "INET", "address": "10.200.0.5", "netmask": 24}]})
    assert "interface_update.aliases.0: The network 10.200.0.0/24 is already in use by another interface." in str(
        e.value
    )
    assert call("interface.has_pending_changes") is False


def test_update_rejects_ipv6_with_small_mtu(dummy0):
    with pytest.raises(ValidationErrors) as e:
        call(
            "interface.update",
            "dummy1",
            {"mtu": 1200, "aliases": [{"type": "INET6", "address": "fd00:201::1", "netmask": 64}]},
        )
    assert "interface_update.mtu: When specifying an IPv6 address, the MTU cannot be smaller than 1280" in str(e.value)
    assert call("interface.has_pending_changes") is False


def test_update_rejects_second_dhcp_interface(dummy0_autoconfigured):
    with pytest.raises(ValidationErrors) as e:
        call("interface.update", "dummy1", {"ipv4_dhcp": True})
    assert "interface_update.ipv4_dhcp: Only one interface can be used for DHCP." in str(e.value)


def test_update_rejects_second_ipv6_autoconf_interface(dummy0_autoconfigured):
    with pytest.raises(ValidationErrors) as e:
        call("interface.update", "dummy1", {"ipv6_auto": True})
    assert "interface_update.ipv6_auto: Only one interface can have IPv6 autoconfiguration enabled." in str(e.value)


def test_update_changes_adds_and_removes_aliases(dummy0):
    call(
        "interface.update",
        "dummy0",
        {
            "aliases": [
                {"type": "INET", "address": "10.200.0.1", "netmask": 25},
                {"type": "INET", "address": "10.200.4.1", "netmask": 24},
                {"type": "INET6", "address": "fd00:200::1", "netmask": 64},
            ],
        },
    )
    commit_and_checkin()
    entry = call("interface.query", [["name", "=", "dummy0"]], {"get": True})
    assert {(a["address"], a["netmask"]) for a in entry["aliases"]} == {
        ("10.200.0.1", 25),
        ("10.200.4.1", 24),
        ("fd00:200::1", 64),
    }
    assert {(a["address"], a["netmask"]) for a in entry["state"]["aliases"] if a["type"] == "INET"} == {
        ("10.200.0.1", 25),
        ("10.200.4.1", 24),
    }


def test_delete_unconfigures_the_link(dummy0):
    call("interface.delete", "dummy0")
    commit_and_checkin()
    assert call("datastore.query", "network.interfaces", [["int_interface", "=", "dummy0"]]) == []
    entry = call("interface.query", [["name", "=", "dummy0"]], {"get": True})
    assert entry["aliases"] == []
    assert [a for a in entry["state"]["aliases"] if a["type"] == "INET"] == []
