from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from middlewared.plugins.ssh import SSHServicePortDelegate
from middlewared.plugins.ssh.utils import listen_addresses
from middlewared.pytest.unit.middleware import Middleware
from middlewared.service import CallError

INTERFACES = [
    {
        "name": "eno1",
        "state": {
            "aliases": [
                {"type": "INET", "address": "192.168.0.10", "netmask": 24},
                {"type": "INET6", "address": "fe80::1", "netmask": 64},
                {"type": "LINK", "address": "00:11:22:33:44:55"},
            ],
        },
    },
    {
        "name": "eno2",
        "state": {
            "aliases": [
                {"type": "INET", "address": "10.0.0.10", "netmask": 24},
                {"type": "INET6", "address": "2001:db8::10", "netmask": 64},
            ],
        },
    },
    {
        "name": "eno3",
        "state": {"aliases": []},
    },
]


@pytest.mark.parametrize(
    "bindiface,internal_ip,expected",
    [
        ([], None, []),
        (["eno3"], None, []),
        (["eno1"], None, ["127.0.0.1", "192.168.0.10", "fe80::1%eno1"]),
        (["eno2"], None, ["127.0.0.1", "10.0.0.10", "2001:db8::10"]),
        (["eno1", "eno2"], None, ["127.0.0.1", "192.168.0.10", "fe80::1%eno1", "10.0.0.10", "2001:db8::10"]),
        (["eno2"], "169.254.10.1", ["127.0.0.1", "10.0.0.10", "2001:db8::10", "169.254.10.1"]),
        # sshd already listens everywhere, the internal interface included.
        ([], "169.254.10.1", []),
        (["eno3"], "169.254.10.1", []),
    ],
)
def test_listen_addresses(bindiface, internal_ip, expected):
    assert listen_addresses(INTERFACES, bindiface, internal_ip) == expected


@pytest.mark.parametrize(
    "tcpport,bindiface,licensed,local_ip,expected",
    [
        (22, [], False, None, [("0.0.0.0", 22), ("::", 22)]),
        # An interface with no address leaves sshd without a `ListenAddress`, so it listens everywhere.
        (22, ["eno3"], False, None, [("0.0.0.0", 22), ("::", 22)]),
        (2222, ["eno2"], False, None, [("127.0.0.1", 2222), ("10.0.0.10", 2222), ("2001:db8::10", 2222)]),
        (
            22,
            ["eno2"],
            True,
            "169.254.10.2",
            [("127.0.0.1", 22), ("10.0.0.10", 22), ("2001:db8::10", 22), ("169.254.10.2", 22)],
        ),
        # `failover.local_ip` raises when the node position is unknown.
        (
            22,
            ["eno2"],
            True,
            CallError("Node MANUAL invalid"),
            [("127.0.0.1", 22), ("10.0.0.10", 22), ("2001:db8::10", 22)],
        ),
        (0, ["eno2"], False, None, []),
    ],
)
@pytest.mark.asyncio
async def test_ssh_port_delegate_ports(tcpport, bindiface, licensed, local_ip, expected):
    m = Middleware()
    m.services.ssh.config = AsyncMock(return_value=SimpleNamespace(tcpport=tcpport, bindiface=bindiface))
    m["interface.query"] = m._query_filter(INTERFACES)
    m["failover.licensed"] = AsyncMock(return_value=licensed)
    if isinstance(local_ip, Exception):
        m["failover.local_ip"] = AsyncMock(side_effect=local_ip)
    else:
        m["failover.local_ip"] = AsyncMock(return_value=local_ip)

    assert await SSHServicePortDelegate(m).get_ports_internal() == expected
