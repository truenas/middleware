from __future__ import annotations

from collections.abc import Iterable
import ipaddress
from types import MappingProxyType
from typing import Any

# The address of each HA node on the internal interface (`failover.local_ip`).
HA_INTERNAL_IPS = MappingProxyType({"A": "169.254.10.1", "B": "169.254.10.2"})


def listen_addresses(
    interfaces: Iterable[dict[str, Any]], bindiface: list[str], ha_node: str | None = None
) -> list[str]:
    """
    Return the addresses sshd listens on for the interfaces named in `bindiface`.

    `ha_node` is this controller's `failover.node` on a system licensed for HA. sshd then also listens on the
    node's internal interface address, which `interface.query` does not report.

    An empty list means sshd listens on every address: `bindiface` is empty, or none of its interfaces has an
    address.
    """
    addresses = []
    for iface in interfaces:
        if iface["name"] not in bindiface:
            continue

        for alias in iface.get("state", {}).get("aliases", []):
            if alias.get("type") in ("INET", "INET6") and alias.get("address"):
                if ipaddress.ip_address(alias["address"]).is_link_local:
                    addresses.append(f"{alias['address']}%{iface['name']}")
                else:
                    addresses.append(alias["address"])

    if addresses:
        addresses.insert(0, "127.0.0.1")
        if internal_ip := HA_INTERNAL_IPS.get(ha_node or ""):
            addresses.append(internal_ip)

    return addresses
