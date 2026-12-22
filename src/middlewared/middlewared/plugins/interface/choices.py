from __future__ import annotations

from middlewared.api.current import ContainerNICDevice, InterfaceChoicesOptions, QueryOptions, VMNICDevice
from middlewared.service import ServiceContext


async def choices(ctx: ServiceContext, options: InterfaceChoicesOptions) -> dict[str, str]:
    interfaces = await ctx.call2(ctx.s.interface.query)
    choices = {i.name: i.description or i.name for i in interfaces}
    for interface in interfaces:
        if interface.description and interface.description != interface.name:
            choices[interface.name] = f"{interface.name}: {interface.description}"

        if any(interface.name.startswith(exclude) for exclude in options.exclude):
            choices.pop(interface.name, None)
        if interface.type in options.exclude_types:
            choices.pop(interface.name, None)
        if not options.lag_ports:
            if interface.type == "LINK_AGGREGATION":
                for port in interface.lag_ports:
                    if port not in options.include:
                        choices.pop(port, None)
        if not options.bridge_members:
            if interface.type == "BRIDGE":
                for member in interface.bridge_members:
                    if member not in options.include:
                        choices.pop(member, None)
        if not options.vlan_parent:
            if interface.type == "VLAN" and interface.vlan_parent_interface:
                choices.pop(interface.vlan_parent_interface, None)
    return choices


async def bridge_members_choices(ctx: ServiceContext, id_: str | None) -> dict[str, str]:
    exclude = {}
    include = {}
    for interface in await ctx.call2(ctx.s.interface.query):
        if interface.type == "BRIDGE":
            if id_ and id_ == interface.id:
                # means this is an existing br interface that is being updated so we need to
                # make sure and return the interfaces members
                include.update({i: i for i in interface.bridge_members})
                exclude.update({interface.id: interface.id})
            else:
                # exclude interfaces that are already part of another bridge
                exclude.update({i: i for i in interface.bridge_members})
                # adding a bridge as a member to another bridge is not allowed
                exclude.update({interface.id: interface.id})
        elif interface.type == "LINK_AGGREGATION":
            # exclude interfaces that are already part of a bond interface
            exclude.update({i: i for i in interface.lag_ports})

        # add the interface to inclusion list and it will be discarded
        # if it was also added to the exclusion list
        include.update({interface.id: interface.id})

    exclude.update({i: i for i in await nic_attach_users(ctx)})

    return {k: v for k, v in include.items() if k not in exclude}


async def nic_attach_users(ctx: ServiceContext) -> dict[str, list[str]]:
    """Return the names of the VMs and containers whose NIC device attaches directly to each interface.

    Such an interface cannot also be a bridge member. The kernel lets a NIC carry either macvlan/macvtap ports or
    a bridge port, not both.
    """
    # Only persisted NIC config is read, so skip the per-instance libvirt status lookup
    options = QueryOptions(extra={"retrieve_status": False})
    users: dict[str, list[str]] = {}
    for instance in await ctx.call2(ctx.s.vm.query, [], options):
        for device in instance.devices:
            attrs = device.attributes
            if isinstance(attrs, VMNICDevice) and attrs.nic_attach and not attrs.nic_attach.startswith("br"):
                users.setdefault(attrs.nic_attach, []).append(f"VM {instance.name!r}")
    for container in await ctx.call2(ctx.s.container.query, [], options):
        for container_device in container.devices:
            container_attrs = container_device.attributes
            if (
                isinstance(container_attrs, ContainerNICDevice)
                and container_attrs.nic_attach
                and not container_attrs.nic_attach.startswith("br")
            ):
                users.setdefault(container_attrs.nic_attach, []).append(f"container {container.name!r}")
    return users


async def lag_ports_choices(ctx: ServiceContext, id_: str | None) -> dict[str, str]:
    exclude = {}
    include = {}
    configured_ifaces = {i["int_interface"] for i in await ctx.middleware.call("datastore.query", "network.interfaces")}
    for interface in await ctx.call2(ctx.s.interface.query):
        if interface.type == "LINK_AGGREGATION":
            if id_ and id_ == interface.id:
                # means this is an existing bond interface that is being updated so we need to
                # make sure and return the interfaces members
                include.update({i: i for i in interface.lag_ports})
                exclude.update({interface.id: interface.id})
            else:
                # exclude interfaces that are already part of another bond
                exclude.update({i: i for i in interface.lag_ports})
                # it's perfectly normal to add a bond as a member interface to another bond
                include.update({interface.id: interface.id})
        elif interface.type == "VLAN":
            # adding a vlan or the vlan's parent interface to a bond is not allowed
            exclude.update({interface.id: interface.id})
            if interface.vlan_parent_interface:
                exclude.update({interface.vlan_parent_interface: interface.vlan_parent_interface})
        elif interface.type == "BRIDGE":
            # adding a br interface to a bond is not allowed
            exclude.update({interface.id: interface.id})
            # exclude interfaces that are already part of a bridge interface
            exclude.update({i: i for i in interface.bridge_members})
        elif interface.id in configured_ifaces:
            # only remaining type of interface is PHYSICAL but if this is
            # an interface that has already been configured then we obviously
            # don't want to allow it to be added to a bond (user will need
            # to wipe the config of said interface before it can be added)
            exclude.update({interface.id: interface.id})

        # add the interface to inclusion list and it will be discarded
        # if it was also added to the exclusion list
        include.update({interface.id: interface.id})

    return {k: v for k, v in include.items() if k not in exclude}


async def vlan_parent_interface_choices(ctx: ServiceContext) -> dict[str, str]:
    return await ctx.call2(
        ctx.s.interface.choices,
        InterfaceChoicesOptions(
            bridge_members=True,
            lag_ports=False,
            vlan_parent=True,
            exclude_types=["BRIDGE", "VLAN"],
        ),
    )
