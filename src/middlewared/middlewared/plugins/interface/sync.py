from __future__ import annotations

import asyncio
from typing import Any

from truenas_pynetif.address.get_links import get_link, get_links
from truenas_pynetif.address.netlink import netlink_route
from truenas_pynetif.netlink import DeviceNotFound, LinkInfo

from middlewared.plugins.interface.dhcp import dhcp_leases, dhcp_reload, dhcp_start
from middlewared.service import ServiceContext

from .addresses import configure_addresses_impl
from .bond import configure_bonds_impl
from .bridge import configure_bridges_impl
from .sync_data import SyncData
from .unconfigure import unconfigure_impl
from .vlan import configure_vlans_impl

__all__ = ("sync_impl", "sync_interface_impl", "sync_interfaces")

_VIRTUAL_PREFIXES = ("br", "bond", "vlan")


def sync_impl(
    ctx: ServiceContext,
    sync_data: SyncData,
    internal_interfaces: tuple[str, ...],
) -> tuple[list[str], list[str], list[str], list[str]]:
    """Configure all interfaces from database to OS, unconfigure those not in database.

    Args:
        ctx: Service context
        sync_data: Combined database data
        internal_interfaces: Interface name prefixes to skip (internal/system interfaces)

    Returns:
        Tuple of (configured_interfaces, interfaces_needing_dhcp, interfaces_to_autoconfigure, failures)
    """
    configured = []
    run_dhcp = []  # interfaces configured in database with int_dhcp=True
    with netlink_route() as sock:
        links: dict[str, LinkInfo] = get_links(sock)

        # 1. Configure bonds
        bond_names = configure_bonds_impl(ctx, sock, links, sync_data)
        for name in bond_names:
            configured.append(name)
            if name in sync_data.interfaces:
                try:
                    if configure_addresses_impl(ctx, sock, links, name, sync_data.interfaces[name], sync_data):
                        run_dhcp.append(name)
                except Exception:
                    ctx.logger.error("Failed to configure addresses for %s", name, exc_info=True)

        # 2. Configure physical interfaces (addresses only, no creation needed)
        for name, iface_config in sync_data.interfaces.items():
            if name.startswith(_VIRTUAL_PREFIXES):
                continue  # Virtual interfaces handled separately
            try:
                if configure_addresses_impl(ctx, sock, links, name, iface_config, sync_data):
                    run_dhcp.append(name)
            except Exception:
                ctx.logger.error("Failed to configure addresses for %s", name, exc_info=True)

        # 3. Configure VLANs (after physical interfaces so parent MTU is set)
        vlan_names = configure_vlans_impl(ctx, sock, links, sync_data)
        for name in vlan_names:
            configured.append(name)
            if name in sync_data.interfaces:
                try:
                    if configure_addresses_impl(ctx, sock, links, name, sync_data.interfaces[name], sync_data):
                        run_dhcp.append(name)
                except Exception:
                    ctx.logger.error("Failed to configure addresses for %s", name, exc_info=True)

        # 4. Configure bridges
        bridge_names, failures = configure_bridges_impl(ctx, sock, links, sync_data)
        for name in bridge_names:
            configured.append(name)
            if name in sync_data.interfaces:
                try:
                    if configure_addresses_impl(ctx, sock, links, name, sync_data.interfaces[name], sync_data):
                        run_dhcp.append(name)
                except Exception:
                    ctx.logger.error("Failed to configure addresses for %s", name, exc_info=True)

        # this is filled when there are NO interfaces in database
        # so we start dhcpcd on all physical NICs as fallback
        autoconfigure = []

        # 5. Unconfigure interfaces not in database
        for name in links:
            if name.startswith(internal_interfaces):
                continue

            if not sync_data.interfaces:
                # NO interfaces configured in database so unconfigure all and
                # autoconfigure physical interfaces (fresh install / rollback)
                unconfigure_impl(ctx, sock, links, name, configured, sync_data)
                if not name.startswith(_VIRTUAL_PREFIXES):
                    autoconfigure.append(name)
            elif name not in sync_data.interfaces:
                # Interface is not in database, so unconfigure it
                unconfigure_impl(ctx, sock, links, name, configured, sync_data)

    return configured, run_dhcp, autoconfigure, failures


def sync_interface_impl(ctx: ServiceContext, name: str, node: str | None = None) -> None:
    """Configure a single interface.

    Args:
        ctx: Service context
        name: Interface name
        node: controller position in an HA system (None otherwise)

    Returns:
        None
    """
    try:
        data = ctx.middleware.call_sync(
            "datastore.query",
            "network.interfaces",
            [("int_interface", "=", name)],
            {"get": True},
        )
    except IndexError:
        return

    aliases = ctx.middleware.call_sync("datastore.query", "network.alias", [("alias_interface", "=", data["id"])])
    if node is None:
        node = ctx.middleware.call_sync("failover.node")

    iface_config = {"interface": data, "aliases": aliases}
    # Physical hot-plugged interfaces are never bond members
    with netlink_route() as sock:
        try:
            link = get_link(sock, name)
        except DeviceNotFound:
            ctx.logger.warning("Interface %s not found", name)
            return None

        if configure_addresses_impl(
            ctx,
            sock,
            {name: link},
            name,
            iface_config,
            SyncData(interfaces={name: iface_config}, node=node),
        ):
            ctx.middleware.run_coroutine(dhcp_start(name))
    return None


async def sync_interfaces(ctx: ServiceContext, wait_dhcp: int | None = None) -> list[str]:
    """Return a description of each interface that the sync could not configure.

    The sync configures the interfaces in the database on the OS. It continues past the failures so that boot
    and rollback still bring up everything else.
    """
    await ctx.middleware.call_hook("interface.pre_sync")
    # The VRRP event thread just reads directly from the database
    # so there is no reason to actually configure the interfaces
    # on the OS first. We can update the thread since the db has
    # already been updated by the time this is called.
    await ctx.middleware.call("vrrpthread.set_non_crit_ifaces")

    interfaces_db = await ctx.middleware.call("datastore.query", "network.interfaces")
    aliases_db = await ctx.middleware.call("datastore.query", "network.alias")
    bonds_db = await ctx.middleware.call("datastore.query", "network.lagginterface")
    bond_members_db = await ctx.middleware.call("datastore.query", "network.lagginterfacemembers")
    vlans_db = await ctx.middleware.call("datastore.query", "network.vlan")
    bridges_db = await ctx.middleware.call("datastore.query", "network.bridge")
    node = await ctx.middleware.call("failover.node")

    iface_configs: dict[str, dict[str, Any]] = {}
    for iface in interfaces_db:
        name = iface["int_interface"]
        iface_configs[name] = {
            "interface": iface,
            "aliases": [a for a in aliases_db if a["alias_interface"]["id"] == iface["id"]],
        }

    sync_data = SyncData(
        interfaces=iface_configs,
        bonds=bonds_db,
        bond_members=bond_members_db,
        vlans=vlans_db,
        bridges=bridges_db,
        node=node,
    )

    internal_interfaces = tuple(await ctx.call2(ctx.s.interface.internal_interfaces))

    cloned_interfaces, run_dhcp, autoconfigure, failures = await ctx.to_thread(
        sync_impl,
        ctx,
        sync_data,
        internal_interfaces,
    )

    interfaces = list(iface_configs.keys())

    # DHCP-enabled interfaces that are already running (not freshly started
    # below) need their dhcpcd.conf reloaded so config changes -- e.g.
    # toggling "Autoconfigure IPv6" (the per-interface noipv6rs option) --
    # take effect without releasing the lease.
    run_dhcp_set = set(run_dhcp)
    reload_dhcp = [
        name for name, cfg in iface_configs.items() if cfg["interface"]["int_dhcp"] and name not in run_dhcp_set
    ]

    if run_dhcp or reload_dhcp:
        # update dhcpcd.conf before we (re)start/reload dhcpcd to ensure the
        # hostname/fqdn, static routers, and per-interface IPv6 autoconf
        # options are set properly
        await ctx.middleware.call("etc.generate", "dhcpcd")

    if run_dhcp:
        await asyncio.wait([ctx.create_task(_run_dhcp(ctx, interface, wait_dhcp)) for interface in run_dhcp])

    for name in reload_dhcp:
        try:
            await dhcp_reload(name)
        except Exception:
            ctx.logger.error("Failed to reload dhcpcd for %s", name, exc_info=True)

    ctx.logger.info("Interfaces in database: {}".format(", ".join(interfaces) or "NONE"))

    if autoconfigure:
        dhcp_aws = [asyncio.ensure_future(dhcp_start(name, wait=wait_dhcp)) for name in autoconfigure]
        if wait_dhcp is not None:
            await asyncio.wait(dhcp_aws, timeout=wait_dhcp)

    # first interface that is configured, we kill dhcpcd on _all_ interfaces
    # but dhcpcd could have added items to /etc/resolv.conf. To "fix" this
    # we run dns.sync which will wipe the contents of resolv.conf and it is
    # expected that the end-user fills this out via the network global webUI page
    # OR if this is a system that has been freshly migrated from CORE to SCALE
    # then we need to make sure that if the user didn't have network configured
    # but left interfaces configured as DHCP only, then we need to generate the
    # /etc/resolv.conf here. In practice, this is a potential race condition
    # here because dhcpcd could not have received a lease from the dhcp server
    # for all the interfaces that have dhcpcd running. There is, currently,
    # no better solution unless we redesigned significant portions of our network
    # API to account for this...
    await ctx.middleware.call("dns.sync")

    try:
        await ctx.call2(ctx.s.staticroute.sync)
    except Exception:
        ctx.logger.info("Failed to sync static routes", exc_info=True)

    try:
        # We may need to set up routes again as they may have been removed while changing IPs
        await ctx.call2(ctx.s.route.sync)
    except Exception:
        ctx.logger.info("Failed to sync routes", exc_info=True)

    await ctx.middleware.call_hook("interface.post_sync")

    return failures


async def _run_dhcp(ctx: ServiceContext, name: str, wait_dhcp: int | None) -> None:
    ctx.logger.debug("Starting DHCP for {}".format(name))
    try:
        await dhcp_start(name, wait=wait_dhcp)
    except Exception:
        ctx.logger.error("Failed to run DHCP for {}".format(name), exc_info=True)
        return
    if wait_dhcp is None:
        return
    lease = await ctx.to_thread(dhcp_leases, name)
    if lease is None or lease.ip_address is None:
        ctx.logger.info("DHCP wait of %ds on %s expired without a lease", wait_dhcp, name)
