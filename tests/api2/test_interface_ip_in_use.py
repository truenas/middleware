import pytest

from middlewared.test.integration.assets.interface import configured_interface, dummy_interfaces
from middlewared.test.integration.utils import call, non_ha_test, ssh

pytestmark = non_ha_test


@pytest.fixture(scope="module")
def addresses():
    with dummy_interfaces("dummy0", "dummy1"):
        with configured_interface(
            "dummy0",
            {
                "aliases": [
                    {"type": "INET", "address": "10.200.0.1", "netmask": 24},
                    {"type": "INET", "address": "10.200.1.1", "netmask": 24},
                    {"type": "INET6", "address": "fd00:200::1", "netmask": 64},
                ],
            },
        ):
            with configured_interface(
                "dummy1",
                {"aliases": [{"type": "INET", "address": "10.200.2.1", "netmask": 24}]},
            ):
                yield


def test_lists_every_address(addresses):
    in_use = {i["address"] for i in call("interface.ip_in_use", {"ipv4": True, "ipv6": True})}
    assert in_use >= {"10.200.0.1", "10.200.1.1", "fd00:200::1", "10.200.2.1"}
    assert not [a for a in in_use if a.startswith("fe80:")]


def test_filters_by_interface(addresses):
    result = call("interface.ip_in_use", {"ipv4": True, "ipv6": False, "interfaces": ["dummy0"]})
    assert {i["address"] for i in result} == {"10.200.0.1", "10.200.1.1"}


def test_accepts_several_interfaces(addresses):
    result = call("interface.ip_in_use", {"ipv4": True, "ipv6": False, "interfaces": ["dummy0", "dummy1"]})
    assert {i["address"] for i in result} == {"10.200.0.1", "10.200.1.1", "10.200.2.1"}


def test_ignores_an_unknown_interface(addresses):
    result = call("interface.ip_in_use", {"ipv4": True, "ipv6": False, "interfaces": ["dummy0", "nope0"]})
    assert {i["address"] for i in result} == {"10.200.0.1", "10.200.1.1"}


def test_empty_interface_list_means_all(addresses):
    everything = {i["address"] for i in call("interface.ip_in_use", {"ipv4": True, "ipv6": True})}
    unfiltered = {i["address"] for i in call("interface.ip_in_use", {"ipv4": True, "ipv6": True, "interfaces": []})}
    assert unfiltered == everything


def test_static_only(addresses):
    ssh("ip addr add 10.200.9.1/24 dev dummy1")
    try:
        everything = {i["address"] for i in call("interface.ip_in_use", {"ipv4": True})}
        static = {i["address"] for i in call("interface.ip_in_use", {"ipv4": True, "static": True})}
    finally:
        ssh("ip addr del 10.200.9.1/24 dev dummy1")
    assert everything >= {"10.200.0.1", "10.200.1.1", "10.200.2.1", "10.200.9.1"}
    assert static >= {"10.200.0.1", "10.200.1.1", "10.200.2.1"}
    assert "10.200.9.1" not in static


def test_any_adds_wildcards(addresses):
    result = call("interface.ip_in_use", {"any": True, "ipv4": True, "ipv6": True})
    assert {i["address"] for i in result} >= {"0.0.0.0", "::", "10.200.0.1"}


def test_interface_filter_keeps_wildcards(addresses):
    result = call("interface.ip_in_use", {"any": True, "ipv4": True, "ipv6": True, "interfaces": ["dummy1"]})
    assert {i["address"] for i in result} == {"0.0.0.0", "::", "10.200.2.1"}


def test_loopback(addresses):
    result = call("interface.ip_in_use", {"loopback": True, "ipv4": True, "ipv6": True})
    assert {i["address"] for i in result} >= {"127.0.0.1", "::1", "10.200.0.1"}


def test_interface_filter_applies_to_loopback(addresses):
    result = call("interface.ip_in_use", {"loopback": True, "ipv4": True, "ipv6": True, "interfaces": ["lo", "dummy0"]})
    assert {i["address"] for i in result} == {"127.0.0.1", "::1", "10.200.0.1", "10.200.1.1", "fd00:200::1"}


def test_hides_ipv6_link_local_by_default(addresses):
    addresses = [i["address"] for i in call("interface.ip_in_use", {"ipv6": True, "interfaces": ["dummy0"]})]
    assert "fd00:200::1" in addresses
    assert not [a for a in addresses if a.startswith("fe80:")]


def test_shows_ipv6_link_local_on_request(addresses):
    result = call("interface.ip_in_use", {"ipv6": True, "ipv6_link_local": True, "interfaces": ["dummy0"]})
    addresses = [i["address"] for i in result]
    assert "fd00:200::1" in addresses
    assert [a for a in addresses if a.startswith("fe80:")]
