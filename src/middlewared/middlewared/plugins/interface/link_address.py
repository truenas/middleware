from __future__ import annotations

import asyncio
from collections.abc import Iterator
import re
from typing import TYPE_CHECKING, Any

from sqlalchemy.exc import IntegrityError

from middlewared.api.base import dump, validate
from middlewared.api.current import InterfaceEntry, VMNICDevice
from middlewared.service import ServiceContext

if TYPE_CHECKING:
    from middlewared.main import Middleware

INTERFACE_FILTERS = [["type", "=", "PHYSICAL"]]
RE_FREEBSD_BRIDGE = re.compile(r"bridge([0-9]+)$")
RE_FREEBSD_LAGG = re.compile(r"lagg([0-9]+)$")

INTERFACE_LINK_ADDRESS_LOCK = asyncio.Lock()


class DuplicateHardwareInterfaceLinkAddresses(Exception):
    def __init__(self, name1: str, name2: str, link_address: str):
        self.name1 = name1
        self.name2 = name2
        self.link_address = link_address
        super().__init__(name1, name2, link_address)

    def __str__(self) -> str:
        return f"Interfaces {self.name1!r} and {self.name2!r} have the same hardware link address {self.link_address!r}"


async def persist_link_addresses(ctx: ServiceContext) -> None:
    try:
        local_key, remote_key = await _get_keys(ctx)

        real_interfaces = RealInterfaceCollection(await ctx.call2(ctx.s.interface.query, INTERFACE_FILTERS))

        real_interfaces_remote = None
        if await ctx.middleware.call("failover.status") == "MASTER":
            try:
                real_interfaces_remote = RealInterfaceCollection(
                    [
                        validate(InterfaceEntry, i)
                        for i in await ctx.middleware.call(
                            "failover.call_remote", "interface.query", [INTERFACE_FILTERS]
                        )
                    ]
                )
            except Exception as e:
                ctx.logger.warning(f"Exception while retrieving remote network interfaces: {e!r}")

        async with INTERFACE_LINK_ADDRESS_LOCK:
            db_interfaces = DatabaseInterfaceCollection(
                await ctx.middleware.call("datastore.query", "network.interface_link_address"),
            )

            for real_interface in real_interfaces:
                name = real_interfaces.get_name(real_interface)
                await _handle_interface(ctx, db_interfaces, name, local_key, real_interface.state.hardware_link_address)
                if real_interfaces_remote is not None:
                    real_interface_remote = real_interfaces_remote.by_name.get(name)
                    if real_interface_remote is None:
                        ctx.logger.warning(f"Interface {name!r} is only present on the local system")
                    else:
                        await _handle_interface(
                            ctx, db_interfaces, name, remote_key, real_interface_remote.state.hardware_link_address
                        )
    except DuplicateHardwareInterfaceLinkAddresses as e:
        ctx.logger.error(f"Not persisting network interfaces link addresses: {e}")
    except Exception:
        ctx.logger.error("Unhandled exception while persisting network interfaces link addresses", exc_info=True)


async def _get_keys(ctx: ServiceContext) -> tuple[str, str]:
    if await ctx.middleware.call("failover.node") == "B":
        return "link_address_b", "link_address"

    return "link_address", "link_address_b"


async def _handle_interface(
    ctx: ServiceContext,
    db_interfaces: DatabaseInterfaceCollection,
    name: str,
    key: str,
    link_address: str,
) -> None:
    interface = db_interfaces.by_name.get(name)
    if interface is None:
        ctx.logger.debug(f"Creating interface {name!r} {key} = {link_address!r}")

        interface = {
            "interface": name,
            "link_address": None,
            "link_address_b": None,
            key: link_address,
        }
        interface["id"] = await ctx.middleware.call("datastore.insert", "network.interface_link_address", interface)
        db_interfaces.interfaces.append(interface)
    elif interface[key] != link_address:
        ctx.logger.debug(f"Updating interface {name!r} {key} = {link_address!r}")

        await ctx.middleware.call(
            "datastore.update", "network.interface_link_address", interface["id"], {key: link_address}
        )


async def local_macs_to_remote_macs(ctx: ServiceContext) -> dict[str, str]:
    local_key, remote_key = await _get_keys(ctx)
    return {
        interface[local_key]: interface[remote_key]
        for interface in await ctx.middleware.call("datastore.query", "network.interface_link_address")
        if interface[local_key] is not None and interface[remote_key] is not None
    }


class InterfaceCollection[T]:
    def __init__(self, interfaces: list[T]):
        self.interfaces = interfaces

    @property
    def by_name(self) -> dict[str, T]:
        return {self.get_name(i): i for i in self.interfaces}

    def __iter__(self) -> Iterator[T]:
        return iter(self.interfaces)

    def get_name(self, i: T) -> str:
        raise NotImplementedError


class DatabaseInterfaceCollection(InterfaceCollection[dict[str, Any]]):
    def get_name(self, i: dict[str, Any]) -> str:
        name: str = i["interface"]
        return name


class RealInterfaceCollection(InterfaceCollection[InterfaceEntry]):
    def __init__(self, interfaces: list[InterfaceEntry]):
        super().__init__(interfaces)

        self.by_link_address: dict[str, InterfaceEntry] = {}
        for i in self.interfaces:
            link_address = i.state.hardware_link_address
            if link_address in self.by_link_address:
                raise DuplicateHardwareInterfaceLinkAddresses(
                    self.by_link_address[link_address].name, i.name, link_address
                )
            self.by_link_address[link_address] = i

    def get_name(self, i: InterfaceEntry) -> str:
        return i.name


class InterfaceRenamer:
    def __init__(self, middleware: Middleware):
        self.middleware = middleware
        self.mapping: dict[str, str] = {}

    def rename(self, old_name: str, new_name: str) -> None:
        self.middleware.logger.info("Renaming interface %r to %r", old_name, new_name)
        self.mapping[old_name] = new_name

    async def commit(self) -> None:
        for interface in await self.middleware.call("datastore.query", "network.interface_link_address"):
            if new_name := self.mapping.get(interface["interface"]):
                self.middleware.logger.info("Renaming hardware interface %r to %r", interface["interface"], new_name)
                try:
                    await self.middleware.call(
                        "datastore.update",
                        "network.interface_link_address",
                        interface["id"],
                        {"interface": new_name},
                        {"ha_sync": False},
                    )
                except IntegrityError:
                    self.middleware.logger.warning(
                        f"Already had configuration for hardware interface {new_name!r}, removing old entry"
                    )
                    await self.middleware.call(
                        "datastore.delete",
                        "network.interface_link_address",
                        interface["id"],
                        {"ha_sync": False},
                    )

        for interface in await self.middleware.call("datastore.query", "network.interfaces", [], {"prefix": "int_"}):
            if new_name := self.mapping.get(interface["interface"]):
                self.middleware.logger.info(
                    "Renaming interface configuration %r to %r", interface["interface"], new_name
                )
                try:
                    await self.middleware.call(
                        "datastore.update",
                        "network.interfaces",
                        interface["id"],
                        {"interface": new_name},
                        {"prefix": "int_", "ha_sync": False},
                    )
                except IntegrityError:
                    self.middleware.logger.warning(
                        f"Already had configuration for interface {new_name!r}, removing old entry"
                    )
                    await self.middleware.call(
                        "datastore.delete",
                        "network.interfaces",
                        interface["id"],
                        {"ha_sync": False},
                    )

        for bridge in await self.middleware.call("datastore.query", "network.bridge"):
            updated = False
            for i, member in enumerate(bridge["members"]):
                if new_name := self.mapping.get(member):
                    self.middleware.logger.info("Changing bridge %r member %r to %r", bridge["id"], member, new_name)
                    bridge["members"][i] = new_name
                    updated = True

            if updated:
                await self.middleware.call(
                    "datastore.update",
                    "network.bridge",
                    bridge["id"],
                    {"members": bridge["members"]},
                    {"ha_sync": False},
                )

        await self._commit_laggs()

        for vlan in await self.middleware.call("datastore.query", "network.vlan"):
            if new_name := self.mapping.get(vlan["vlan_pint"]):
                self.middleware.logger.info(
                    "Changing VLAN %r parent NIC from %r to %r", vlan["vlan_vint"], vlan["vlan_pint"], new_name
                )
                await self.middleware.call(
                    "datastore.update",
                    "network.vlan",
                    vlan["id"],
                    {"vlan_pint": new_name},
                    {"ha_sync": False},
                )

        # We use vm.device.query because attributes.dtype filter won't work with datastore plugin as attributes
        # column is not serialized at the point datastore plugin applies filters
        for vm_device in await self.middleware.call2(
            self.middleware.services.vm.device.query, [["attributes.dtype", "=", "NIC"]]
        ):
            attributes = vm_device.attributes
            if not isinstance(attributes, VMNICDevice) or not attributes.nic_attach:
                continue
            if new_name := self.mapping.get(attributes.nic_attach):
                self.middleware.logger.info(
                    "Changing VM NIC device %r from %r to %r", vm_device.id, attributes.nic_attach, new_name
                )
                await self.middleware.call(
                    "datastore.update",
                    "vm.device",
                    vm_device.id,
                    {
                        "attributes": {**dump(attributes), "nic_attach": new_name},
                    },
                    {"ha_sync": False},
                )

    async def _commit_laggs(self) -> None:
        lagg_members = await self.middleware.call(
            "datastore.query", "network.lagginterfacemembers", [], {"prefix": "lagg_"}
        )
        lagg_members_changed = False
        for lagg_member in lagg_members:
            if new_name := self.mapping.get(lagg_member["physnic"]):
                self.middleware.logger.info(
                    "Changing LAGG member %r physical NIC from %r to %r",
                    lagg_member["id"],
                    lagg_member["physnic"],
                    new_name,
                )
                lagg_member["physnic"] = new_name
                lagg_member.pop("delete", None)
                lagg_members_changed = True

                for other_lagg_member in lagg_members:
                    if other_lagg_member["id"] != lagg_member["id"]:
                        if other_lagg_member["physnic"] == new_name:
                            other_lagg_member["delete"] = True

        for lagg_member in lagg_members:
            if lagg_member.get("delete"):
                self.middleware.logger.info(
                    "Deleting LAGG member %r as it uses physical NIC which is now also used in another LAGG member",
                    lagg_member["physnic"],
                )

        if lagg_members_changed:
            for lagg_member in lagg_members:
                await self.middleware.call(
                    "datastore.delete",
                    "network.lagginterfacemembers",
                    lagg_member["id"],
                    {"ha_sync": False},
                )
            for order, lagg_member in enumerate(lagg_members):
                if "delete" not in lagg_member:
                    await self.middleware.call(
                        "datastore.insert",
                        "network.lagginterfacemembers",
                        {
                            "interfacegroup": lagg_member["interfacegroup"]["id"],
                            "physnic": lagg_member["physnic"],
                            "ordernum": order,
                        },
                        {"prefix": "lagg_", "ha_sync": False},
                    )


async def setup(middleware: Middleware) -> None:
    try:
        interface_renamer = InterfaceRenamer(middleware)

        if await middleware.call("failover.node") == "B":
            link_address_key = "link_address_b"
        else:
            link_address_key = "link_address"

        real_interfaces = RealInterfaceCollection(
            await middleware.call2(middleware.services.interface.query, INTERFACE_FILTERS)
        )

        # Migrate BSD network interfaces to Linux
        for db_interface in await middleware.call("datastore.query", "network.interfaces", [], {"prefix": "int_"}):
            if m := RE_FREEBSD_BRIDGE.match(db_interface["interface"]):
                interface_renamer.rename(db_interface["interface"], f"br{m.group(1)}")

            if m := RE_FREEBSD_LAGG.match(db_interface["interface"]):
                interface_renamer.rename(db_interface["interface"], f"bond{m.group(1)}")

        db_interfaces = DatabaseInterfaceCollection(
            await middleware.call("datastore.query", "network.interface_link_address"),
        )
        for db_interface in db_interfaces:
            if db_interface[link_address_key] is not None:
                real_interface_by_link_address = real_interfaces.by_link_address.get(db_interface[link_address_key])
                if real_interface_by_link_address is None:
                    middleware.logger.warning(
                        "Interface with link address %r does not exist anymore (its name was %r)",
                        db_interface[link_address_key],
                        db_interface["interface"],
                    )
                    continue

                if real_interface_by_link_address.name == db_interface["interface"]:
                    continue

                middleware.logger.info(
                    "Interface %r is now %r (matched by link address %r)",
                    db_interface["interface"],
                    real_interface_by_link_address.name,
                    db_interface[link_address_key],
                )
                interface_renamer.rename(db_interface["interface"], real_interface_by_link_address.name)

        await interface_renamer.commit()
    except DuplicateHardwareInterfaceLinkAddresses as e:
        middleware.logger.error(f"Not migrating network interfaces: {e}")
    except Exception:
        middleware.logger.error("Unhandled exception while migrating network interfaces", exc_info=True)

    await middleware.call2(middleware.services.interface.persist_link_addresses)
