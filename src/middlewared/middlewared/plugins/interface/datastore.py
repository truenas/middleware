from __future__ import annotations

from collections.abc import AsyncIterator
import ipaddress
from typing import Any

from middlewared.api.current import FecModeName, InterfaceCreate, InterfaceEntry
from middlewared.service import ServiceContext


def interface_row(data: InterfaceCreate | InterfaceEntry, fec_mode: FecModeName | None) -> dict[str, Any]:
    """Return the `network.interfaces` columns of an interface without the `int_` prefix."""
    return {
        "name": data.description,
        "dhcp": data.ipv4_dhcp,
        "ipv6auto": data.ipv6_auto,
        "vhid": data.failover_vhid,
        "critical": data.failover_critical,
        "group": data.failover_group,
        "mtu": data.mtu or None,
        "fec_mode": fec_mode,
    }


def aliases_rows(data: InterfaceCreate | InterfaceEntry) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Return the address columns of the `network.interfaces` row and the `network.alias` rows.

    The first IP address goes to the `network.interfaces` row. Every other address becomes a
    `network.alias` row.
    """
    aliases = []
    iface: dict[str, Any] = {"address": "", "address_b": "", "netmask": "", "version": "", "vip": ""}
    for idx in range(len(data.aliases)):
        a = data.aliases[idx]
        ipb = ""
        if idx < len(data.failover_aliases):
            ipb = data.failover_aliases[idx].address
        ipv = ""
        if idx < len(data.failover_virtual_aliases):
            ipv = data.failover_virtual_aliases[idx].address
        version = ipaddress.ip_interface(a.address).version
        if idx == 0:
            iface["address"] = a.address
            iface["address_b"] = ipb
            iface["netmask"] = a.netmask
            iface["version"] = version
            iface["vip"] = ipv
        else:
            aliases.append(
                {
                    "address": a.address,
                    "address_b": ipb,
                    "netmask": a.netmask,
                    "version": version,
                    "vip": ipv,
                }
            )

    return iface, aliases


async def create_interface_rows(
    ctx: ServiceContext,
    data: InterfaceCreate | InterfaceEntry,
    attrs: dict[str, Any],
    fec_mode: FecModeName | None,
) -> AsyncIterator[int]:
    """Yield the id of the inserted `network.interfaces` row, then insert its `network.alias` rows."""
    interface_attrs, aliases = aliases_rows(data)
    interface_attrs.update(attrs)

    interface_id: int = await ctx.middleware.call(
        "datastore.insert",
        "network.interfaces",
        {**interface_row(data, fec_mode), **interface_attrs},
        {"prefix": "int_"},
    )
    yield interface_id

    for alias in aliases:
        alias["interface"] = interface_id
        await ctx.middleware.call("datastore.insert", "network.alias", alias, {"prefix": "alias_"})


async def set_lag_ports(ctx: ServiceContext, lag_id: int, lag_ports: list[str]) -> list[int]:
    lagports_ids = []
    for idx, i in enumerate(lag_ports):
        lagports_ids.append(
            await ctx.middleware.call(
                "datastore.insert",
                "network.lagginterfacemembers",
                {"interfacegroup": lag_id, "ordernum": idx, "physnic": i},
                {"prefix": "lagg_"},
            )
        )

        # If the link aggregation member was configured we need to reset it,
        # including removing all its IP addresses.
        portinterface = await ctx.middleware.call(
            "datastore.query",
            "network.interfaces",
            [("interface", "=", i)],
            {"prefix": "int_"},
        )
        if portinterface:
            portinterface = portinterface[0]
            portinterface.update(
                {
                    "dhcp": False,
                    "address": "",
                    "address_b": "",
                    "netmask": 0,
                    "ipv6auto": False,
                    "vip": "",
                    "vhid": None,
                    "critical": False,
                    "group": None,
                    "mtu": None,
                }
            )
            await ctx.middleware.call(
                "datastore.update",
                "network.interfaces",
                portinterface["id"],
                portinterface,
                {"prefix": "int_"},
            )
            await ctx.middleware.call(
                "datastore.delete",
                "network.alias",
                [("alias_interface", "=", portinterface["id"])],
            )
    return lagports_ids
