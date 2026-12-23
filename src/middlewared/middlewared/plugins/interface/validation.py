from __future__ import annotations

import ipaddress

from middlewared.api.base import BaseModel
from middlewared.api.current import InterfaceCreate, InterfaceEntry
from middlewared.service import CallError, ServiceContext, ValidationErrors

from .choices import nic_attach_users
from .interface_types import InterfaceType, validate_name


def reset_failover_fields[T: BaseModel](data: T) -> T:
    """Return a copy of `data` with the failover fields cleared.

    A system without an HA license stores every interface in this state.
    """
    return data.model_copy(
        update={
            "failover_critical": False,
            "failover_group": None,
            "failover_aliases": [],
            "failover_vhid": None,
            "failover_virtual_aliases": [],
        }
    )


async def validate_interface(
    ctx: ServiceContext,
    verrors: ValidationErrors,
    schema_name: str,
    data: InterfaceCreate | InterfaceEntry,
    itype: str,
    update: InterfaceEntry | None = None,
) -> None:
    def _get_filters(key: str) -> list[list[str]]:
        if update:
            return [[key, "!=", update.id]]
        return []

    cant = " cannot be changed."
    required = " is required when configuring HA."
    validation_attrs = {
        "aliases": ["Active node IP address", cant, required],
        "failover_aliases": ["Standby node IP address", cant, required],
        "failover_virtual_aliases": ["Virtual IP address", cant, required],
        "failover_group": ["Failover group number", cant, required],
        "mtu": ["MTU", cant],
        "ipv4_dhcp": ["DHCP", cant],
        "ipv6_auto": ["Autoconfig for IPv6", cant],
    }

    ifaces = {i.name: i for i in await ctx.call2(ctx.s.interface.query, _get_filters("id"))}
    ds_ifaces = await ctx.middleware.call("datastore.query", "network.interfaces", _get_filters("int_interface"))

    if "name" in data.model_fields_set and data.name in ifaces:
        verrors.add(f"{schema_name}.name", "Interface name is already in use.")

    if data.ipv4_dhcp and any(x["int_dhcp"] and not ifaces[x["int_interface"]].fake for x in ds_ifaces):
        verrors.add(f"{schema_name}.ipv4_dhcp", "Only one interface can be used for DHCP.")

    if data.ipv6_auto and any(x["int_ipv6auto"] and not ifaces[x["int_interface"]].fake for x in ds_ifaces):
        verrors.add(f"{schema_name}.ipv6_auto", "Only one interface can have IPv6 autoconfiguration enabled.")

    await ctx.to_thread(validate_aliases, verrors, schema_name, data, ifaces)

    bridge_used = {}
    vlan_used = {}
    lag_used = {}
    for name, iface in ifaces.items():
        if name.startswith("br"):
            for port in iface.bridge_members:
                bridge_used[port] = name
        elif name.startswith("vlan"):
            vlan_used[iface.vlan_parent_interface] = name
        elif name.startswith("bond"):
            for port in iface.lag_ports:
                lag_used[port] = name

    if itype == "PHYSICAL":
        if data.name in lag_used:
            lag_name = lag_used.get(data.name)
            for k, v in validation_attrs.items():
                if getattr(data, k):
                    verrors.add(f"{schema_name}.{k}", f"Interface in use by {lag_name}. {str(v[0]) + str(v[1])}")
    elif itype == "BRIDGE":
        if "name" in data.model_fields_set:
            try:
                validate_name(InterfaceType.BRIDGE, data.name)
            except ValueError as e:
                verrors.add(f"{schema_name}.name", str(e))
        nic_attach_used = {}
        if data.bridge_members:
            nic_attach_used = await nic_attach_users(ctx)
        for i, member in enumerate(data.bridge_members):
            if member not in ifaces:
                verrors.add(f"{schema_name}.bridge_members.{i}", "Not a valid interface.")
                continue
            if member in bridge_used:
                verrors.add(
                    f"{schema_name}.bridge_members.{i}",
                    f"Interface {member} is currently in use by {bridge_used[member]}.",
                )
            elif member in lag_used:
                verrors.add(
                    f"{schema_name}.bridge_members.{i}",
                    f"Interface {member} is currently in use by {lag_used[member]}.",
                )
            elif member in nic_attach_used:
                verrors.add(
                    f"{schema_name}.bridge_members.{i}",
                    f"Interface {member} is currently in use by {', '.join(nic_attach_used[member])} "
                    "(NIC device attached directly to it). Attach the device to the bridge instead.",
                )
    elif itype == "LINK_AGGREGATION":
        if "name" in data.model_fields_set:
            try:
                validate_name(InterfaceType.LINK_AGGREGATION, data.name)
            except ValueError as e:
                verrors.add(f"{schema_name}.name", str(e))
        if data.lag_protocol not in await ctx.call2(ctx.s.interface.lag_supported_protocols):
            verrors.add(
                f"{schema_name}.lag_protocol",
                f"TrueNAS SCALE does not support LAG protocol {data.lag_protocol}",
            )
        lag_ports = data.lag_ports
        if not lag_ports:
            verrors.add(f"{schema_name}.lag_ports", "This field cannot be empty.")
        ds_ifaces_set = {i["int_interface"] for i in ds_ifaces}
        for i, member in enumerate(lag_ports):
            _schema = f"{schema_name}.lag_ports.{i}"
            if member not in ifaces:
                verrors.add(_schema, f'"{member}" is not a valid interface.')
            elif member in lag_used:
                verrors.add(_schema, f"Interface {member} is currently in use by {lag_used[member]}.")
            elif member in bridge_used:
                verrors.add(_schema, f"Interface {member} is currently in use by {bridge_used[member]}.")
            elif ifaces[member].type == "VLAN":
                verrors.add(_schema, "VLAN interfaces are not allowed.")
            elif ifaces[member].type == "BRIDGE":
                verrors.add(_schema, "Bridge interfaces are not allowed.")
            elif member in vlan_used:
                verrors.add(_schema, f"Interface {member} is currently in use by {vlan_used[member]}.")
            elif member in ds_ifaces_set:
                verrors.add(_schema, f"Interface {member} is currently in use")
    elif itype == "VLAN":
        if "name" in data.model_fields_set:
            try:
                validate_name(InterfaceType.VLAN, data.name)
            except ValueError as e:
                verrors.add(f"{schema_name}.name", str(e))
        parent = data.vlan_parent_interface
        if parent not in ifaces:
            verrors.add(f"{schema_name}.vlan_parent_interface", "Not a valid interface.")
        elif parent in lag_used:
            verrors.add(
                f"{schema_name}.vlan_parent_interface",
                f"Interface {parent} is currently in use by {lag_used[parent]}.",
            )
        elif parent.startswith("br"):
            verrors.add(
                f"{schema_name}.vlan_parent_interface",
                "Bridge interfaces are not allowed.",
            )
        else:
            parent_iface = ifaces[parent]
            if data.mtu and data.mtu > (parent_iface.mtu or 1500):
                verrors.add(
                    f"{schema_name}.mtu",
                    "VLAN MTU cannot be bigger than parent interface.",
                )

    aliases = [*data.aliases, *data.failover_aliases, *data.failover_virtual_aliases]
    if data.mtu and data.mtu < 1280 and any(i.type == "INET6" for i in aliases):
        # we set the minimum MTU to 68 for IPv4 (per https://tools.ietf.org/html/rfc791)
        # however, the minimum MTU for IPv6 is 1280 (per https://tools.ietf.org/html/rfc2460)
        # so we need to make sure that if a IPv6 address is provided the minimum isn't
        # smaller than 1280.
        verrors.add(f"{schema_name}.mtu", "When specifying an IPv6 address, the MTU cannot be smaller than 1280")

    if await ctx.middleware.call("failover.licensed"):
        failover = await ctx.middleware.call("failover.config")
        ha_configured = await ctx.middleware.call("failover.status") != "SINGLE"
        if ha_configured and not failover["disabled"]:
            raise CallError("Failover needs to be disabled to perform network configuration changes.")

        # have to make sure that active, standby and virtual ip addresses are equal
        active_node_ips = len(data.aliases)
        standby_node_ips = len(data.failover_aliases)
        virtual_node_ips = len(data.failover_virtual_aliases)
        are_equal = active_node_ips == standby_node_ips == virtual_node_ips
        if not are_equal:
            verrors.add(
                f"{schema_name}.failover_aliases",
                "The number of active, standby and virtual IP addresses must be the same.",
            )

        if not update:
            failover_attrs = set([k for k, v in validation_attrs.items() if k not in ("mtu", "ipv4_dhcp", "ipv6_auto")])
            configured_attrs = set([i for i in failover_attrs if getattr(data, i)])

            if configured_attrs:
                for attr in failover_attrs - configured_attrs:
                    verrors.add(
                        f"{schema_name}.{attr}",
                        f"{str(validation_attrs[attr][0]) + str(validation_attrs[attr][2])}",
                    )
        else:
            if data.failover_critical and data.failover_group is None:
                verrors.add(
                    f"{schema_name}.failover_group",
                    "A failover group is required when configuring a critical failover interface.",
                )

        # creating a "failover" lagg interface on HA systems and trying
        # to mark it "critical for failover" isn't allowed as it can cause
        # delays in the failover process. (Sometimes failure entirely.)
        # However, using this type of lagg interface for "non-critical"
        # workloads (i.e. webUI management) is acceptable.
        if itype == "LINK_AGGREGATION":
            # there is a chance that we have failover lagg ints marked critical
            # for failover in the db so to prevent the webUI from disallowing
            # the user to update those interfaces, we'll only enforce this on
            # newly created laggs.
            if not update:
                if data.failover_critical and data.lag_protocol == "FAILOVER":
                    msg = 'A bond interface using the "Failover" protocol '
                    msg += "is not allowed to be marked critical for failover."
                    verrors.add(f"{schema_name}.failover_critical", msg)
                elif virtual_node_ips == 0 and data.failover_critical:
                    # We allow "empty" bond configurations because, most often times,
                    # the user will put vlans on top of it. However, some users
                    # will mark the bond interface as critical for failover and
                    # will NOT mark the child interfaces critical for failover. This
                    # paints the false impression that when the bond goes down, a
                    # failover event will be generated. This is not the case because
                    # we act upon network events for generating failover events. If
                    # the bond has no IP address, then it will not generate a failover
                    # event and because the child interface isn't marked critical for
                    # failover, a failover will not take place.
                    msg = "A bond interface that is marked critical for failover must"
                    msg += " have ip addresses configured."
                    verrors.add(f"{schema_name}.failover_critical", msg)

    if update:
        try:
            current_aliases = {alias.address for alias in update.aliases}
            new_aliases = {alias.address for alias in data.aliases}
            removed_aliases = current_aliases - new_aliases

            if removed_aliases:
                apps_using_ips = await ctx.call2(ctx.s.app.used_host_ips)
                for removed_ip in removed_aliases:
                    if removed_ip in apps_using_ips:
                        apps_list = ", ".join(apps_using_ips[removed_ip])
                        verrors.add(
                            f"{schema_name}.aliases",
                            f"IP address {removed_ip} cannot be removed as it is being used by apps: {apps_list}",
                        )
        except Exception:
            # If app check fails, log but don't block interface update
            ctx.logger.exception("Failed to check apps using IPs during interface validation")


def validate_aliases(
    verrors: ValidationErrors,
    schema_name: str,
    data: InterfaceCreate | InterfaceEntry,
    ifaces: dict[str, InterfaceEntry],
) -> None:
    used_networks_ipv4 = []
    used_networks_ipv6 = []
    for iface in ifaces.values():
        for iface_alias in filter(lambda x: x.type in ("INET", "INET6"), iface.aliases):
            network = ipaddress.ip_network(f"{iface_alias.address}/{iface_alias.netmask}", strict=False)
            if iface_alias.type == "INET":
                used_networks_ipv4.append(network)
            else:
                used_networks_ipv6.append(network)

    for i in range(len(data.aliases)):
        alias = data.aliases[i]
        alias_network = ipaddress.ip_network(f"{alias.address}/{alias.netmask}", strict=False)
        if alias_network.version == 4:
            used_networks = used_networks_ipv4
        else:
            used_networks = used_networks_ipv6

        for used_network in used_networks:
            if used_network.overlaps(alias_network):
                verrors.add(
                    f"{schema_name}.aliases.{i}",
                    f"The network {alias_network} is already in use by another interface.",
                )
                break
