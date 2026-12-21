import pytest

from middlewared.service_exception import ValidationErrors
from middlewared.test.integration.assets.interface import created_interface, dummy_interfaces
from middlewared.test.integration.utils import call, non_ha_test

pytestmark = non_ha_test


@pytest.fixture(scope="module")
def bridge():
    with dummy_interfaces("dummy3"):
        with created_interface({"type": "BRIDGE", "bridge_members": ["dummy3"]}) as entry:
            yield entry


def test_lag_rejects_a_bridge_port(bridge):
    with pytest.raises(ValidationErrors) as e:
        call("interface.create", {"type": "LINK_AGGREGATION", "lag_protocol": "FAILOVER", "lag_ports": ["br0"]})
    assert str(e.value) == "[EINVAL] interface_create.lag_ports.0: Bridge interfaces are not allowed.\n"
    assert call("interface.has_pending_changes") is False
