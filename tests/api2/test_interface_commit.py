import time

import pytest

from middlewared.service_exception import CallError
from middlewared.test.integration.assets.interface import configured_interface, dummy_interfaces
from middlewared.test.integration.utils import call, non_ha_test, ssh

pytestmark = non_ha_test


@pytest.fixture(scope="module")
def dummy0():
    with dummy_interfaces("dummy0"):
        with configured_interface(
            "dummy0",
            {"description": "first dummy", "aliases": [{"type": "INET", "address": "10.200.0.1", "netmask": 24}]},
        ) as entry:
            yield entry


@pytest.fixture
def pending_change(dummy0):
    call("interface.update", "dummy0", {"description": "pending"})
    try:
        yield
    finally:
        call("interface.rollback")
        assert call("interface.has_pending_changes") is False


def test_commit_and_checkin(dummy0):
    assert call("interface.has_pending_changes") is False
    call("interface.update", "dummy0", {"description": "checked in"})
    assert call("interface.has_pending_changes") is True
    call("interface.commit", {"rollback": True, "checkin_timeout": 30})
    assert call("interface.checkin_waiting") > 0
    call("interface.checkin")
    assert call("interface.checkin_waiting") is None
    assert call("interface.has_pending_changes") is False
    assert call("interface.query", [["name", "=", "dummy0"]], {"get": True})["description"] == "checked in"


def test_rollback_timer_expires(dummy0):
    call("interface.create", {"type": "VLAN", "name": "vlan101", "vlan_parent_interface": "dummy0", "vlan_tag": 101})
    call("interface.commit", {"rollback": True, "checkin_timeout": 5})
    assert "vlan101" in ssh("ip -br link")
    for _ in range(30):
        if not call("interface.has_pending_changes"):
            break
        time.sleep(1)
    assert call("interface.has_pending_changes") is False
    assert call("interface.query", [["name", "=", "vlan101"]]) == []
    assert "vlan101" not in ssh("ip -br link")
    assert "10.200.0.1" in ssh("ip -4 addr show dummy0")


def test_cancel_rollback_keeps_pending_changes(dummy0):
    before = call("interface.query", [["name", "=", "dummy0"]], {"get": True})["description"]
    call("interface.update", "dummy0", {"description": "not checked in"})
    call("interface.commit", {"rollback": True, "checkin_timeout": 30})
    call("interface.cancel_rollback")
    assert call("interface.checkin_waiting") is None
    assert call("interface.has_pending_changes") is True
    call("interface.rollback")
    assert call("interface.has_pending_changes") is False
    assert call("interface.query", [["name", "=", "dummy0"]], {"get": True})["description"] == before


def test_save_network_config_needs_pending_changes(dummy0):
    assert call("interface.has_pending_changes") is False
    with pytest.raises(CallError, match="There are no pending interface changes"):
        call("interface.save_network_config", {"ipv4gateway": "10.200.0.254"})


def test_save_network_config_rejects_unreachable_gateway(pending_change):
    with pytest.raises(CallError, match="'10.250.0.1' is not reachable from any interface on the system"):
        call("interface.save_network_config", {"ipv4gateway": "10.250.0.1"})


def test_save_network_config_gateway_rolls_back_with_the_pending_change(dummy0):
    original = call("network.configuration.config")["ipv4gateway"]
    call("interface.update", "dummy0", {"description": "pending"})
    try:
        call("interface.save_network_config", {"ipv4gateway": "10.200.0.254"})
        assert call("network.configuration.config")["ipv4gateway"] == "10.200.0.254"
    finally:
        call("interface.rollback")
    assert call("interface.has_pending_changes") is False
    assert call("network.configuration.config")["ipv4gateway"] == original
