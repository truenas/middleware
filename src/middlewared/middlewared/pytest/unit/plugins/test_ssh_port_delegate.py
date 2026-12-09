from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from middlewared.plugins.ssh import SSHServicePortDelegate
from middlewared.plugins.ssh.utils import listen_addresses
from middlewared.pytest.unit.middleware import Middleware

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
    "bindiface,expected",
    [
        ([], []),
        (["eno3"], []),
        (["eno1"], ["127.0.0.1", "192.168.0.10", "fe80::1%eno1"]),
        (["eno2"], ["127.0.0.1", "10.0.0.10", "2001:db8::10"]),
        (["eno1", "eno2"], ["127.0.0.1", "192.168.0.10", "fe80::1%eno1", "10.0.0.10", "2001:db8::10"]),
    ],
)
def test_listen_addresses(bindiface, expected):
    assert listen_addresses(INTERFACES, bindiface) == expected


@pytest.mark.parametrize(
    "tcpport,bindiface,expected",
    [
        (22, [], [("0.0.0.0", 22), ("::", 22)]),
        # An interface with no address leaves sshd without a `ListenAddress`, so it listens everywhere.
        (22, ["eno3"], [("0.0.0.0", 22), ("::", 22)]),
        (2222, ["eno2"], [("127.0.0.1", 2222), ("10.0.0.10", 2222), ("2001:db8::10", 2222)]),
        (0, ["eno2"], []),
    ],
)
@pytest.mark.asyncio
async def test_ssh_port_delegate_ports(tcpport, bindiface, expected):
    m = Middleware()
    m.services.ssh.config = AsyncMock(return_value=SimpleNamespace(tcpport=tcpport, bindiface=bindiface))
    m["interface.query"] = m._query_filter(INTERFACES)

    assert await SSHServicePortDelegate(m).get_ports_internal() == expected
