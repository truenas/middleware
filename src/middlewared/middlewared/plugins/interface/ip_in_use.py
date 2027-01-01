from __future__ import annotations

import ipaddress
from typing import Any

from truenas_pynetif.address.constants import AddressFamily
from truenas_pynetif.address.netlink import get_addresses, netlink_route

from middlewared.api.base import validate
from middlewared.api.current import InterfaceIPInUseItem, InterfaceIPInUseOptions
from middlewared.service import ServiceContext


def ip_in_use(ctx: ServiceContext, options: InterfaceIPInUseOptions) -> list[InterfaceIPInUseItem]:
    list_of_ip = []
    static_ips = {}
    specified_interfaces = options.interfaces
    if options.static:
        licensed = ctx.middleware.call_sync("failover.licensed")
        for i in ctx.call_sync2(ctx.s.interface.query):
            if specified_interfaces and i.name not in specified_interfaces:
                continue

            if licensed:
                for alias in i.failover_virtual_aliases:
                    static_ips[alias.address] = alias.address
            else:
                for alias in i.aliases:
                    static_ips[alias.address] = alias.address

    if options.any:
        if options.ipv4:
            list_of_ip.append(
                InterfaceIPInUseItem(type="INET", address="0.0.0.0", netmask=0, broadcast="255.255.255.255")
            )
        if options.ipv6:
            list_of_ip.append(InterfaceIPInUseItem(type="INET6", address="::", netmask=0, broadcast="ff02::1"))

    ignore_nics = ctx.call_sync2(ctx.s.interface.internal_interfaces)
    if options.loopback:
        ignore_nics.remove("lo")
        static_ips["127.0.0.1"] = "127.0.0.1"
        static_ips["::1"] = "::1"

    ignore_prefixes = tuple(ignore_nics)
    link_local_net = ipaddress.ip_network("fe80::/64")
    with netlink_route() as sock:
        for addr in get_addresses(sock):
            if not addr.ifname:
                continue

            if addr.ifname.startswith(ignore_prefixes):
                continue

            if specified_interfaces and addr.ifname not in specified_interfaces:
                continue

            if addr.family == AddressFamily.INET:
                if not options.ipv4:
                    continue
                addr_type = "INET"
            elif addr.family == AddressFamily.INET6:
                if not options.ipv6:
                    continue
                if not options.ipv6_link_local:
                    if ipaddress.ip_address(addr.address) in link_local_net:
                        continue
                addr_type = "INET6"
            else:
                continue

            if options.static and addr.address not in static_ips:
                continue

            entry: dict[str, Any] = {
                "type": addr_type,
                "address": addr.address,
                "netmask": addr.prefixlen,
            }
            if addr.broadcast:
                entry["broadcast"] = addr.broadcast
            list_of_ip.append(validate(InterfaceIPInUseItem, entry))

    return list_of_ip
