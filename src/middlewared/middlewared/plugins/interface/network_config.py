from __future__ import annotations

from ipaddress import ip_address, ip_interface
from typing import Literal

from truenas_pynetif.address.netlink import get_default_route, netlink_route

from middlewared.api.base import dump
from middlewared.api.current import InterfaceSaveNetworkConfigArgs
from middlewared.service import CallError, ServiceContext


def network_config_to_be_removed(
    ctx: ServiceContext,
) -> list[Literal["ipv4gateway", "nameserver1", "nameserver2", "nameserver3"]]:
    # FIXME: What about IPv6??
    rtgw = None
    with netlink_route() as sock:
        if default_route := get_default_route(sock):
            rtgw = default_route.gateway

    netconfig = ctx.call_sync2(ctx.s.network.configuration.config)
    will_be_removed: list[Literal["ipv4gateway", "nameserver1", "nameserver2", "nameserver3"]] = []

    if rtgw:
        # default route in kernel
        if not ctx.middleware.call_sync("datastore.query", "network.interfaces"):
            # no interfaces in database
            will_be_removed.append("ipv4gateway")
        elif netconfig.ipv4gateway != rtgw:
            # route specified in the database does not match the default route in the kernel
            will_be_removed.append("ipv4gateway")

    for ns in ("nameserver1", "nameserver2", "nameserver3"):
        if getattr(netconfig.state, ns) and not getattr(netconfig, ns):
            # nameserver is set at the OS level (via DHCP) but is not set in the database
            will_be_removed.append(ns)

    return will_be_removed


async def save_network_config(ctx: ServiceContext, config: InterfaceSaveNetworkConfigArgs) -> None:
    gw = ip_address(config.ipv4gateway)
    new_config = {
        "gc_ipv4gateway": gw.exploded,
        **{"gc_" + k: v for k, v in dump(config, exclude={"ipv4gateway"}).items()},
    }
    for iface in await ctx.middleware.call("datastore.query", "network.interfaces"):
        gw_reachable = False
        try:
            gw_reachable = gw in ip_interface(f"{iface['int_address']}/{iface['int_netmask']}").network
        except ValueError:
            # these can be "empty" interface entries so there will be no ip or netmask
            # (i.e. when someone creates a VLAN whose parent doesn't have a "config" associated to it)
            continue
        else:
            if gw_reachable:
                await ctx.middleware.call("datastore.update", "network.globalconfiguration", 1, new_config)
                return

    for iface in await ctx.middleware.call("datastore.query", "network.alias"):
        if gw in ip_interface(f"{iface['alias_address']}/{iface['alias_netmask']}").network:
            await ctx.middleware.call("datastore.update", "network.globalconfiguration", 1, new_config)
            return

    raise CallError(f"{str(gw)!r} is not reachable from any interface on the system.")
