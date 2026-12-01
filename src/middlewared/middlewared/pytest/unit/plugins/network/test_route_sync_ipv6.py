from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from middlewared.plugins.network_routes import route_sync


@pytest.mark.parametrize(
    "cur_gateway,cur_iface,dbgw,expected",
    [
        ("fe80::1", "eth0", "fe80::1%eth1", {"gateway": "fe80::1", "name": "eth1"}),
        ("fe80::1", "eth0", "fe80::2%eth0", {"gateway": "fe80::2", "name": "eth0"}),
        ("fe80::1", "eth0", "fe80::1%eth0", None),
        ("fe80::1", "eth0", "fe80::1", None),
        ("2001:db8::1", "eth0", "2001:db8::1", None),
    ],
)
def test_sync_ip6_default_route(cur_gateway, cur_iface, dbgw, expected):
    cur_gw = SimpleNamespace(gateway=cur_gateway, oif_name=cur_iface, oif=2)
    with (
        patch.object(route_sync, "get_default_route", return_value=cur_gw),
        patch.object(route_sync, "change_route") as change_route,
        patch.object(route_sync, "add_route") as add_route,
    ):
        route_sync._sync_ip6_impl(Mock(), Mock(), dbgw)

    add_route.assert_not_called()
    if expected is None:
        change_route.assert_not_called()
    else:
        change_route.assert_called_once()
        assert change_route.call_args.kwargs == expected
