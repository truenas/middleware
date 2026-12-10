from __future__ import annotations

from collections.abc import Iterable
import ipaddress
from typing import Any


def listen_addresses(
    interfaces: Iterable[dict[str, Any]], bindiface: list[str], internal_ip: str | None = None
) -> list[str]:
    """
    Return the addresses sshd listens on for the interfaces named in `bindiface`.

    `internal_ip` is this HA node's `failover.local_ip`. sshd also listens on it, because `interface.query` does
    not report the internal interface.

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
        if internal_ip:
            addresses.append(internal_ip)

    return addresses
