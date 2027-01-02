from __future__ import annotations

import asyncio
import contextlib
from typing import Any

from truenas_pylicensed.features import LicenseFeature
from truenas_pynetif.ethtool import NetlinkError, get_ethtool
from truenas_pynetif.interface_state import list_interface_states

from middlewared.api.base import updated
from middlewared.api.current import (
    FecModeName,
    InterfaceCommitOptions,
    InterfaceCreate,
    InterfaceEntry,
    InterfaceUpdate,
    QueryOptions,
)
from middlewared.common.listen import ListenDelegate
from middlewared.service import CallError, CRUDServicePart, InstanceNotFound, ServiceContext, ValidationErrors
import middlewared.sqlalchemy as sa
from middlewared.utils.lang import undefined
from middlewared.utils.types import AuditCallback

from .datastore import aliases_rows, create_interface_rows, interface_row, set_lag_ports
from .extend import extend_interface, ignore_usb_nics, missing_interface_state
from .pending import get_datastores, restore_datastores
from .sync import sync_interfaces
from .validation import reset_failover_fields, validate_interface


class NetworkAliasModel(sa.Model):
    __tablename__ = "network_alias"

    id = sa.Column(sa.Integer(), primary_key=True)
    alias_interface_id = sa.Column(sa.Integer(), sa.ForeignKey("network_interfaces.id", ondelete="CASCADE"), index=True)
    alias_address = sa.Column(sa.String(45), default="")
    alias_version = sa.Column(sa.Integer())
    alias_netmask = sa.Column(sa.Integer())
    alias_address_b = sa.Column(sa.String(45), default="")
    alias_vip = sa.Column(sa.String(45), default="")


class NetworkBridgeModel(sa.Model):
    __tablename__ = "network_bridge"

    id = sa.Column(sa.Integer(), primary_key=True)
    members = sa.Column(sa.JSON(list), default=[])
    interface_id = sa.Column(sa.ForeignKey("network_interfaces.id", ondelete="CASCADE"))
    stp = sa.Column(sa.Boolean())
    enable_learning = sa.Column(sa.Boolean(), default=True)


class NetworkInterfaceModel(sa.Model):
    __tablename__ = "network_interfaces"

    id = sa.Column(sa.Integer, primary_key=True)
    int_interface = sa.Column(sa.String(300), unique=True)
    int_name = sa.Column(sa.String(120))
    int_dhcp = sa.Column(sa.Boolean(), default=False)
    int_address = sa.Column(sa.String(45), default="")
    int_address_b = sa.Column(sa.String(45), default="")
    int_version = sa.Column(sa.Integer())
    int_netmask = sa.Column(sa.Integer())
    int_ipv6auto = sa.Column(sa.Boolean(), default=False)
    int_vip = sa.Column(sa.String(45), nullable=True)
    int_vhid = sa.Column(sa.Integer(), nullable=True)
    int_critical = sa.Column(sa.Boolean(), default=False)
    int_group = sa.Column(sa.Integer(), nullable=True)
    int_mtu = sa.Column(sa.Integer(), nullable=True)
    int_fec_mode = sa.Column(sa.String(10), nullable=True)


class NetworkInterfaceLinkAddressModel(sa.Model):
    __tablename__ = "network_interface_link_address"

    id = sa.Column(sa.Integer, primary_key=True)
    interface = sa.Column(sa.String(300))
    link_address = sa.Column(sa.String(17), nullable=True)
    link_address_b = sa.Column(sa.String(17), nullable=True)


class NetworkLaggInterfaceModel(sa.Model):
    __tablename__ = "network_lagginterface"

    id = sa.Column(sa.Integer, primary_key=True)
    lagg_interface_id = sa.Column(sa.Integer(), sa.ForeignKey("network_interfaces.id", ondelete="CASCADE"))
    lagg_protocol = sa.Column(sa.String(120))
    lagg_xmit_hash_policy = sa.Column(sa.String(8), nullable=True)
    lagg_lacpdu_rate = sa.Column(sa.String(4), nullable=True)


class NetworkLaggInterfaceMemberModel(sa.Model):
    __tablename__ = "network_lagginterfacemembers"

    id = sa.Column(sa.Integer, primary_key=True)
    lagg_ordernum = sa.Column(sa.Integer())
    lagg_physnic = sa.Column(sa.String(120), unique=True)
    lagg_interfacegroup_id = sa.Column(sa.ForeignKey("network_lagginterface.id", ondelete="CASCADE"), index=True)


class NetworkVlanModel(sa.Model):
    __tablename__ = "network_vlan"

    id = sa.Column(sa.Integer(), primary_key=True)
    vlan_vint = sa.Column(sa.String(120))
    vlan_pint = sa.Column(sa.String(300))
    vlan_tag = sa.Column(sa.Integer())
    vlan_description = sa.Column(sa.String(120))
    vlan_pcp = sa.Column(sa.Integer(), nullable=True)


def available_fec_modes(ctx: ServiceContext, id_: str) -> list[FecModeName]:
    try:
        modes: list[FecModeName] = get_ethtool().get_fec_modes(id_)
        return modes
    except NetlinkError as e:
        ctx.logger.error(f"Failed to retrieve available FEC modes for {id_}", exc_info=e)
        return []


class InterfaceServicePart(CRUDServicePart[InterfaceEntry, str]):
    _entry = InterfaceEntry

    def __init__(self, context: ServiceContext):
        super().__init__(context)
        self.original_datastores: dict[str, Any] = {}
        self.rollback_timer: asyncio.TimerHandle | None = None
        self.listen_delegates: list[ListenDelegate[Any]] = []

    async def _query_rows(
        self,
        filters: list[Any],
        options: QueryOptions,
        extra: dict[str, Any],
    ) -> list[dict[str, Any]]:
        return await self.to_thread(self._query_rows_sync, bool(extra.get("retrieve_names_only")))

    def _query_rows_sync(self, retrieve_names_only: bool) -> list[dict[str, Any]]:
        data: dict[str, dict[str, Any]] = {}
        configs = {i["int_interface"]: i for i in self.middleware.call_sync("datastore.query", "network.interfaces")}
        ha_hardware = self.middleware.call_sync("system.is_ha_capable")
        ignore = self.call_sync2(self.s.interface.internal_interfaces)
        skip_usb_nics = ignore_usb_nics(self, ha_hardware)
        for name, iface in list_interface_states().items():
            if (name in ignore) or (iface.cloned and name not in configs):
                continue
            elif skip_usb_nics and iface.bus == "usb":
                continue

            if retrieve_names_only:
                data[name] = {"name": name}
                continue

            try:
                data[name] = extend_interface(self, iface.asdict(), configs, ha_hardware)
            except OSError:
                self.logger.warning("Failed to get interface state for %s", name, exc_info=True)

        for name, config in filter(lambda x: x[0] not in data, configs.items()):
            if retrieve_names_only:
                data[name] = {"name": name}
            else:
                data[name] = extend_interface(
                    self,
                    missing_interface_state(config["int_interface"], config["int_name"]),
                    configs,
                    ha_hardware,
                    fake=True,
                )
        return list(data.values())

    async def get_instance(self, id_: str, extra: dict[str, Any] | None = None) -> InterfaceEntry:
        rows = await self.query([["id", "=", id_]], QueryOptions(extra=extra or {}))
        if not rows:
            raise InstanceNotFound(f"Interface {id_} does not exist")

        return rows[0]

    async def do_create(self, data: InterfaceCreate) -> InterfaceEntry:
        verrors = ValidationErrors()
        await self.middleware.call("network.common.check_failover_disabled", "interface.create", verrors)

        required_attrs: tuple[str, ...] = ()
        if data.type == "LINK_AGGREGATION":
            required_attrs = ("lag_protocol",)
        elif data.type == "VLAN":
            required_attrs = ("vlan_parent_interface", "vlan_tag")
        for i in required_attrs:
            if getattr(data, i) is undefined:
                verrors.add(f"interface_create.{i}", "This field is required")
        verrors.check()

        await validate_interface(self, verrors, "interface_create", data, data.type)
        verrors.check()

        if not await self.middleware.call("failover.licensed"):
            data = reset_failover_fields(data)

        await self.save_datastores()

        if data.name is not undefined:
            name = data.name
        else:
            name = await self.get_next({"BRIDGE": "br", "LINK_AGGREGATION": "bond", "VLAN": "vlan"}[data.type])

        interface_id = lag_id = None
        try:
            async for interface_id in create_interface_rows(self, data, {"interface": name}, None):
                if data.type == "BRIDGE":
                    await self.middleware.call(
                        "datastore.insert",
                        "network.bridge",
                        {
                            "interface": interface_id,
                            "members": data.bridge_members,
                            "stp": data.stp,
                            "enable_learning": data.enable_learning,
                        },
                    )
                elif data.type == "LINK_AGGREGATION":
                    lag_proto = data.lag_protocol.lower()
                    xmit = lacpdu_rate = None
                    if lag_proto in ("lacp", "loadbalance"):
                        # Based on stress testing done by the performance team, we default to layer2+3
                        # because the system default is layer2 and with the system default outbound
                        # traffic did not use the other ports in the lagg. Using layer2+3 fixed it.
                        xmit = "layer2+3"
                        if data.xmit_hash_policy is not None:
                            xmit = data.xmit_hash_policy.lower()

                        if lag_proto == "lacp":
                            # obviously, lacpdu_rate does not apply to any lagg mode except for lacp
                            lacpdu_rate = "slow"
                            if data.lacpdu_rate:
                                lacpdu_rate = data.lacpdu_rate.lower()

                    lag_id = await self.middleware.call(
                        "datastore.insert",
                        "network.lagginterface",
                        {
                            "lagg_interface": interface_id,
                            "lagg_protocol": lag_proto,
                            "lagg_xmit_hash_policy": xmit,
                            "lagg_lacpdu_rate": lacpdu_rate,
                        },
                    )
                    await set_lag_ports(self, lag_id, data.lag_ports)
                elif data.type == "VLAN":
                    await self.middleware.call(
                        "datastore.insert",
                        "network.vlan",
                        {
                            "vlan_vint": name,
                            "vlan_pint": data.vlan_parent_interface,
                            "vlan_tag": data.vlan_tag,
                            "vlan_pcp": data.vlan_pcp,
                        },
                    )
        except Exception:
            if lag_id:
                with contextlib.suppress(Exception):
                    await self.middleware.call("datastore.delete", "network.lagginterface", lag_id)
            if interface_id:
                await self.middleware.call("datastore.delete", "network.interfaces", interface_id)
            raise

        return await self.get_instance(name)

    async def get_next(self, prefix: str, start: int = 0) -> str:
        number = start
        ifaces = [
            i["int_interface"]
            for i in await self.middleware.call(
                "datastore.query",
                "network.interfaces",
                [("int_interface", "^", prefix)],
            )
        ]
        while f"{prefix}{number}" in ifaces:
            number += 1
        return f"{prefix}{number}"

    async def do_update(self, audit_callback: AuditCallback, id_: str, data: InterfaceUpdate) -> InterfaceEntry:
        verrors = ValidationErrors()
        await self.middleware.call("network.common.check_failover_disabled", "interface.update", verrors)

        iface = await self.get_instance(id_)
        audit_callback(iface.name)

        new = updated(iface, data)

        await validate_interface(self, verrors, "interface_update", new, iface.type, update=iface)
        licensed = await self.middleware.call("failover.licensed")
        if licensed and (
            (data.ipv4_dhcp is not undefined and data.ipv4_dhcp) or (data.ipv6_auto is not undefined and data.ipv6_auto)
        ):
            verrors.add("interface_update.dhcp", "Enabling DHCPv4/v6 on HA systems is unsupported.")

        if data.fec_mode is not undefined:
            entitlement = await self.call2(self.s.truenas.entitlements.check, LicenseFeature.NETWORK_FEC)
            if entitlement.entitled:
                if new.type == "PHYSICAL":
                    if available := available_fec_modes(self, id_):
                        if data.fec_mode not in available:
                            verrors.add(
                                "interface_update.fec_mode",
                                f"Unsupported FEC mode. Available: {', '.join(available)}",
                            )
                    else:
                        verrors.add(
                            "interface_update.fec_mode", "This interface does not support FEC mode configuration."
                        )
                else:
                    verrors.add("interface_update.fec_mode", "FEC mode can only be set on physical interfaces.")
            else:
                verrors.add("interface_update.fec_mode", entitlement.message)

        verrors.check()

        if not licensed:
            new = reset_failover_fields(new)

        await self.save_datastores()

        interface_id = None
        try:
            config = await self.middleware.call("datastore.query", "network.interfaces", [("int_interface", "=", id_)])
            if not config:
                async for i in create_interface_rows(self, new, {"interface": iface.name}, new.fec_mode):
                    interface_id = i
                config = await self.middleware.call(
                    "datastore.query", "network.interfaces", [("id", "=", interface_id)]
                )
            config = config[0]
            if interface_id is None and config["int_interface"] != new.name:
                await self.middleware.call(
                    "datastore.update",
                    "network.interfaces",
                    config["id"],
                    {"int_interface": new.name},
                )

            if iface.type == "PHYSICAL":
                link_address_update = {"link_address": iface.state.hardware_link_address}
                if await self.call2(self.s.truenas.is_ix_hardware):
                    if await self.middleware.call("failover.node") == "B":
                        link_address_update = {"link_address_b": iface.state.hardware_link_address}
                link_address_row = await self.middleware.call(
                    "datastore.query",
                    "network.interface_link_address",
                    [["interface", "=", new.name]],
                )
                if link_address_row:
                    await self.middleware.call(
                        "datastore.update",
                        "network.interface_link_address",
                        link_address_row[0]["id"],
                        link_address_update,
                    )
                else:
                    await self.middleware.call(
                        "datastore.insert",
                        "network.interface_link_address",
                        {
                            "interface": new.name,
                            "link_address": None,
                            "link_address_b": None,
                            **link_address_update,
                        },
                    )

            if iface.type == "BRIDGE":
                options = {}
                if data.bridge_members is not undefined:
                    options["members"] = data.bridge_members
                for key in ("stp", "enable_learning"):
                    if getattr(data, key) is not undefined:
                        options[key] = getattr(data, key)
                if options:
                    filters = [("interface", "=", config["id"])]
                    await self.middleware.call("datastore.update", "network.bridge", filters, options)
            elif iface.type == "LINK_AGGREGATION":
                xmit = lacpdu = None
                if new.lag_protocol in ("LACP", "LOADBALANCE"):
                    xmit = new.xmit_hash_policy or "layer2+3"
                    if new.lag_protocol == "LACP":
                        lacpdu = new.lacpdu_rate or "slow"

                lag_id = await self.middleware.call(
                    "datastore.update",
                    "network.lagginterface",
                    [("lagg_interface", "=", config["id"])],
                    {
                        "lagg_protocol": (new.lag_protocol or "").lower(),
                        "lagg_xmit_hash_policy": xmit,
                        "lagg_lacpdu_rate": lacpdu,
                    },
                )
                if data.lag_ports is not undefined:
                    await self.middleware.call(
                        "datastore.delete",
                        "network.lagginterfacemembers",
                        [("lagg_interfacegroup", "=", lag_id)],
                    )
                    await set_lag_ports(self, lag_id, data.lag_ports)
            elif iface.type == "VLAN":
                await self.middleware.call(
                    "datastore.update",
                    "network.vlan",
                    [("vlan_vint", "=", iface.name)],
                    {
                        "vint": new.name,
                        "pint": new.vlan_parent_interface,
                        "tag": new.vlan_tag,
                        "pcp": new.vlan_pcp,
                    },
                    {"prefix": "vlan_"},
                )

            if not interface_id:
                interface_attrs, new_aliases = aliases_rows(new)
                await self.middleware.call(
                    "datastore.update",
                    "network.interfaces",
                    config["id"],
                    {**interface_row(new, new.fec_mode), **interface_attrs},
                    {"prefix": "int_"},
                )

                filters = [("interface", "=", config["id"])]
                prefix = {"prefix": "alias_"}
                for curr in await self.middleware.call("datastore.query", "network.alias", filters, prefix):
                    if curr["address"] not in [i["address"] for i in new_aliases]:
                        # being deleted
                        await self.middleware.call("datastore.delete", "network.alias", curr["id"])
                    else:
                        for idx, new_alias in enumerate(new_aliases[:]):
                            if curr["address"] == new_alias["address"]:
                                for key in new_alias.keys():
                                    if curr[key] != new_alias[key]:
                                        # it's being updated
                                        await self.middleware.call(
                                            "datastore.update", "network.alias", curr["id"], new_alias, prefix
                                        )
                                        new_aliases.pop(idx)
                                        break
                                else:
                                    # nothing has changed but was included in the response
                                    # so ignore it and remove from list
                                    new_aliases.pop(idx)

                # getting here means the remainder of the entries in `new_aliases` are actually
                # new aliases being added
                for new_alias in new_aliases:
                    await self.middleware.call(
                        "datastore.insert",
                        "network.alias",
                        dict(interface=config["id"], **new_alias),
                        {"prefix": "alias_"},
                    )
        except Exception:
            if interface_id:
                with contextlib.suppress(Exception):
                    await self.middleware.call("datastore.delete", "network.interfaces", interface_id)
            raise

        return await self.get_instance(new.name)

    async def do_delete(self, audit_callback: AuditCallback, id_: str) -> str:
        verrors = ValidationErrors()
        schema = "interface.delete"
        await self.middleware.call("network.common.check_failover_disabled", schema, verrors)

        iface = await self.get_instance(id_)
        filters = [("type", "=", "VLAN"), ("vlan_parent_interface", "=", iface.id)]
        if vlans := ", ".join([i.name for i in await self.query(filters)]):
            verrors.add(schema, f"The following VLANs depend on this interface: {vlans}")

        verrors.check()
        audit_callback(iface.name)

        await self.save_datastores()

        await self.delete_network_interface(id_)

        return id_

    async def delete_network_interface(self, oid: str, *, parents: set[str] | None = None) -> str:
        parents = (parents or set()) | {oid}

        for lagg in await self.middleware.call(
            "datastore.query", "network.lagginterface", [("lagg_interface__int_interface", "=", oid)]
        ):
            for lagg_member in await self.middleware.call(
                "datastore.query", "network.lagginterfacemembers", [("lagg_interfacegroup", "=", lagg["id"])]
            ):
                if lagg_member["lagg_physnic"] in parents:
                    continue

                await self.delete_network_interface(lagg_member["lagg_physnic"], parents=parents)

            await self.middleware.call("datastore.delete", "network.lagginterface", lagg["id"])

        await self.middleware.call("datastore.delete", "network.vlan", [("vlan_pint", "=", oid)])
        await self.middleware.call("datastore.delete", "network.vlan", [("vlan_vint", "=", oid)])

        await self.middleware.call("datastore.delete", "network.interfaces", [("int_interface", "=", oid)])

        return oid

    async def save_datastores(self) -> None:
        if self.original_datastores:
            return

        self.original_datastores = await get_datastores(self)

    def cancel_rollback_timer(self) -> None:
        if self.rollback_timer:
            self.rollback_timer.cancel()
        self.rollback_timer = None

    async def rollback(self) -> None:
        self.cancel_rollback_timer()
        # We do not check for failover disabled in here because we may be reverting
        # the first time HA is being set up and this was already checked during commit.
        if self.original_datastores:
            await restore_datastores(self, self.original_datastores)
            self.original_datastores.clear()

        # All entries are deleted from the network tables on a rollback operation.
        # This breaks `failover.status` on TrueNAS HA systems.
        # Because of this, we need to manually sync the database to the standby
        # controller.
        await self.middleware.call_hook("interface.post_rollback")

        await self.sync()

    def checkin(self, clear_cache: bool) -> None:
        self.cancel_rollback_timer()
        if clear_cache:
            self.original_datastores = {}

    def checkin_waiting(self) -> int | None:
        if self.rollback_timer:
            remaining = self.rollback_timer.when() - asyncio.get_event_loop().time()
            if remaining > 0:
                return int(remaining)
        return None

    async def commit(self, options: InterfaceCommitOptions) -> None:
        verrors = ValidationErrors()
        schema = "interface.commit"
        await self.middleware.call("network.common.check_failover_disabled", schema, verrors)
        await self.middleware.call("network.common.check_dhcp_or_aliases", schema, verrors)
        verrors.check()

        try:
            if failures := await self.sync():
                raise CallError(f"Failed to apply interface changes: {'; '.join(failures)}")
        except Exception:
            if options.rollback:
                await self.rollback()
            raise

        if options.rollback and options.checkin_timeout:
            loop = asyncio.get_event_loop()
            self.rollback_timer = loop.call_later(
                options.checkin_timeout, lambda: self.middleware.create_task(self.rollback())
            )
        else:
            self.original_datastores = {}

    async def sync(self, wait_dhcp: int | None = None) -> list[str]:
        return await sync_interfaces(self, wait_dhcp)
