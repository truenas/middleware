from collections.abc import Callable
import socket
from typing import Concatenate

from truenas_pynetif.address.constants import AddressFamily
from truenas_pynetif.address.netlink import (
    add_route,
    change_route,
    delete_route,
    get_default_route,
    get_links,
    netlink_route,
)
from truenas_pynetif.netlink import NetlinkError

from middlewared.plugins.interface.dhcp import dhcp_leases
from middlewared.service import ServiceContext

__all__ = ("sync_impl",)


def _apply_route[**P](
    ctx: ServiceContext,
    op: Callable[Concatenate[socket.socket, P], None],
    sock: socket.socket,
    msg: str,
    /,
    *args: P.args,
    **kwargs: P.kwargs,
) -> None:
    """Run a route operation and log failures so the rest of the sync continues."""
    try:
        op(sock, *args, **kwargs)
    except (NetlinkError, OSError) as e:
        # OSError covers a gateway interface name that no longer exists
        ctx.logger.error("%s: %r", msg, e)


def _get_default_ip4_route_from_dhcpcd(ctx: ServiceContext, sock: socket.socket) -> str | None:
    """Return the IPv4 gateway from DHCP leases, or None if not found."""
    ifaces = ctx.middleware.call_sync("datastore.query", "network.interfaces")
    if ifaces:
        ifaces = [i["int_interface"] for i in ifaces if i["int_dhcp"]]
    else:
        ignore = tuple(ctx.middleware.call_sync("interface.internal_interfaces"))
        ifaces = list()
        for iface in get_links(sock):
            if not iface.startswith(ignore):
                ifaces.append(iface)

    for i in ifaces:
        lease = dhcp_leases(i)
        if lease and lease.routers:
            # Make sure to get first route only
            return lease.routers.split()[0]
    return None


def _sync_ip4_impl(ctx: ServiceContext, sock: socket.socket, dbgw: str | None) -> None:
    """Synchronize the kernel's IPv4 default route with the database configuration."""
    cur_gw = get_default_route(sock, family=AddressFamily.INET)
    if not dbgw:
        # no gateway specified in db, so let's see if one
        # is installed via dhcpcd on any of the interfaces
        dbgw = _get_default_ip4_route_from_dhcpcd(ctx, sock)

    if dbgw:
        if not cur_gw:
            # there is a gateway in our database (dbgw) but
            # we don't currently have one installed in OS (cur_gw)
            # so we'll add it
            ctx.logger.info("Adding IPv4 default route to %s", dbgw)
            # Error could be (101, Network host unreachable)
            # This error occurs in random race conditions.
            # For example, can occur in the following scenario:
            #   1. delete all configured interfaces on system
            #   2. interface.sync() gets called and starts dhcp
            #       on all interfaces detected on the system
            #   3. route.sync() gets called which eventually
            #       calls dhcp_leases which reads a file on
            #       disk to see if we have any previously
            #       defined default gateways from DHCP.
            #       However, by the time we read this file,
            #       DHCP could still be requesting an
            #       address from the DHCP server
            #   4. so when we try to install our own default
            #       gateway manually (even though DHCP will
            #       do this for us) it will fail expectedly here.
            # Either way, let's log the error.
            _apply_route(ctx, add_route, sock, f"Failed adding IPv4 default route to {dbgw}", gateway=dbgw)
        elif cur_gw.gateway != dbgw:
            # there is a gateway installed in OS (cur_gw) but
            # it doesn't match what the gateway is in our db
            # so we'll change it
            ctx.logger.info(
                "Changing IPv4 default route from %s to %s",
                cur_gw.gateway,
                dbgw,
            )
            _apply_route(ctx, change_route, sock, f"Failed changing IPv4 default route to {dbgw}", gateway=dbgw)
    elif cur_gw:
        # there is no gateway in the database but there is
        # one installed in the OS so we'll remove it
        ctx.logger.info("Removing IPv4 default route: %s", cur_gw.gateway)
        _apply_route(
            ctx,
            delete_route,
            sock,
            f"Failed removing IPv4 default route {cur_gw.gateway}",
            gateway=cur_gw.gateway,
        )


def _sync_ip6_impl(ctx: ServiceContext, sock: socket.socket, dbgw: str | None) -> None:
    """Synchronize the kernel's IPv6 default route with the database configuration."""
    cur_gw = get_default_route(sock, family=AddressFamily.INET6)
    dbgw_iface = None
    if dbgw and dbgw.count("%") == 1:
        dbgw, dbgw_iface = dbgw.split("%")

    if dbgw:
        if not cur_gw:
            # there is a gateway in our database (dbgw) but
            # we don't currently have one installed in OS (cur_gw)
            # so we'll add it
            ctx.logger.info("Adding IPv6 default route to %s", dbgw)
            _apply_route(
                ctx,
                add_route,
                sock,
                f"Failed adding IPv6 default route to {dbgw}",
                gateway=dbgw,
                name=dbgw_iface,
            )
        elif cur_gw.gateway != dbgw or (dbgw_iface and cur_gw.oif_name != dbgw_iface):
            # there is a gateway installed in OS (cur_gw) but
            # it doesn't match what the gateway is in our db
            # so we'll change it
            ctx.logger.info(
                "Changing IPv6 default route from %s dev %s to %s",
                cur_gw.gateway,
                cur_gw.oif_name,
                f"{dbgw} dev {dbgw_iface}" if dbgw_iface else dbgw,
            )
            _apply_route(
                ctx,
                change_route,
                sock,
                f"Failed changing IPv6 default route to {dbgw}",
                gateway=dbgw,
                name=dbgw_iface,
            )
    elif cur_gw:
        # there is no gateway in the database but there is
        # one installed in the OS. If we do not have any
        # interface with ipv6 SLAAC enabled, then we'll
        # remove the route.
        if not ctx.middleware.call_sync(
            "datastore.query",
            "network.interfaces",
            [
                ["int_interface", "=", cur_gw.oif_name],
                ["int_ipv6auto", "=", True],
            ],
        ):
            ctx.logger.info("Removing IPv6 default route: %s", cur_gw.gateway)
            _apply_route(
                ctx,
                delete_route,
                sock,
                f"Failed removing IPv6 default route {cur_gw.gateway}",
                gateway=cur_gw.gateway,
                index=cur_gw.oif,
            )


def sync_impl(ctx: ServiceContext) -> None:
    """Synchronize the kernel's default routes with the database configuration."""
    # Generate dhcpcd.conf so we can ignore routes (def gw) option
    # in case there is one explicitly set in network config
    ctx.middleware.call_sync("etc.generate", "dhcpcd")
    config = ctx.middleware.call_sync("datastore.query", "network.globalconfiguration", [], {"get": True})
    with netlink_route() as sock:
        _sync_ip4_impl(ctx, sock, config["gc_ipv4gateway"])
        _sync_ip6_impl(ctx, sock, config["gc_ipv6gateway"])
