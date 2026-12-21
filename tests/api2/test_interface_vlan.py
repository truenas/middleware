import pytest

from middlewared.service_exception import ValidationErrors
from middlewared.test.integration.assets.interface import created_interface, dummy_interfaces
from middlewared.test.integration.utils import call, non_ha_test

pytestmark = non_ha_test


@pytest.fixture(scope="module")
def vlan():
    with dummy_interfaces("dummy0"):
        with created_interface(
            {"type": "VLAN", "name": "vlan100", "vlan_parent_interface": "dummy0", "vlan_tag": 100}
        ) as entry:
            yield entry


@pytest.mark.parametrize(
    "port,message",
    [
        ("vlan100", "interface_create.lag_ports.0: VLAN interfaces are not allowed."),
        ("dummy0", "interface_create.lag_ports.0: Interface dummy0 is currently in use by vlan100."),
    ],
)
def test_lag_rejects_a_vlan_related_port(vlan, port, message):
    with pytest.raises(ValidationErrors) as e:
        call("interface.create", {"type": "LINK_AGGREGATION", "lag_protocol": "FAILOVER", "lag_ports": [port]})
    assert str(e.value) == f"[EINVAL] {message}\n"
    assert call("interface.has_pending_changes") is False
