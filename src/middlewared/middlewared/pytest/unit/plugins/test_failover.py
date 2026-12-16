from unittest.mock import AsyncMock, patch

import pytest

from middlewared.plugins.failover import FailoverService, mismatch_nics
from middlewared.pytest.unit.middleware import Middleware
from middlewared.service_exception import ValidationErrors


@pytest.mark.parametrize(
    "local_mac_to_name,remote_mac_to_name,local_macs_to_remote_macs,missing_local,missing_remote",
    [
        ({"00:01": "eth0"}, {"00:02": "eth0"}, {"00:01": "00:02"}, [], []),
        ({"00:01": "eth0"}, {"00:02": "enp0s3"}, {"00:01": "00:02"}, [], []),
        ({"00:01": "eth0", "00:a1": "eth1"}, {"00:02": "eth0"}, {"00:01": "00:02"},
         [], ["eth1 (has no known remote pair)"]),
        ({"00:01": "eth0"}, {"00:02": "eth0", "00:a2": "eth1"}, {"00:01": "00:02"},
         ["eth1 (has no known local pair)"], []),
        ({"00:01": "eth0"}, {"00:03": "enp0s3"}, {"00:01": "00:02"},
         ["enp0s3 (has no known local pair)"], ["00:02 (local name eth0)"]),
        ({"00:03": "eth0"}, {"00:02": "enp0s3"}, {"00:01": "00:02"},
         ["00:01 (remote name enp0s3)"], ["eth0 (has no known remote pair)"]),
    ],
)
def test_mismatch_nics(local_mac_to_name, remote_mac_to_name, local_macs_to_remote_macs, missing_local, missing_remote):
    assert mismatch_nics(
        local_mac_to_name,
        remote_mac_to_name,
        local_macs_to_remote_macs,
    ) == (
        missing_local,
        missing_remote,
    )


def _failover_service(is_single_master_node):
    # `Middleware` raises KeyError for a method that is not mocked here. So the tests also
    # fail if the update starts fenced, raises a failover event or calls the other node.
    m = Middleware()
    m["failover.node"] = lambda: "B"
    m["failover.is_single_master_node"] = lambda: is_single_master_node
    m["datastore.config"] = lambda *args: {"id": 1, "disabled": False, "master_node": "A", "timeout": 0}
    m["datastore.update"] = AsyncMock()
    return m, FailoverService(m)


@pytest.mark.parametrize("master", [{"master": True}, {"master": False}, {}])
@pytest.mark.asyncio
async def test_disabling_failover_only_saves_the_config(master):
    m, service = _failover_service(True)

    with patch.object(FailoverService, "config", AsyncMock(return_value={})):
        await service.do_update({"disabled": True, **master})

    m["datastore.update"].assert_awaited_once_with(
        "system.failover", 1, {"id": 1, "disabled": True, "master_node": "B", "timeout": 0},
    )


@pytest.mark.asyncio
async def test_update_is_refused_on_the_standby():
    m, service = _failover_service(False)

    with pytest.raises(ValidationErrors, match="only be changed on the active controller"):
        await service.do_update({"disabled": True})

    m["datastore.update"].assert_not_awaited()
