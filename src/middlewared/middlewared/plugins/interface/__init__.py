from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal, overload

from middlewared.api import api_method
from middlewared.api.base import IPvAnyAddress, validate
from middlewared.api.current import (
    FecModeName,
    InterfaceAvailableFecModesArgs,
    InterfaceAvailableFecModesResult,
    InterfaceBridgeMembersChoicesArgs,
    InterfaceBridgeMembersChoicesResult,
    InterfaceCancelRollbackArgs,
    InterfaceCancelRollbackResult,
    InterfaceCheckinArgs,
    InterfaceCheckinResult,
    InterfaceCheckinWaitingArgs,
    InterfaceCheckinWaitingResult,
    InterfaceChoicesArgs,
    InterfaceChoicesOptions,
    InterfaceChoicesResult,
    InterfaceCommitArgs,
    InterfaceCommitOptions,
    InterfaceCommitResult,
    InterfaceCreate,
    InterfaceCreateArgs,
    InterfaceCreateResult,
    InterfaceDeleteArgs,
    InterfaceDeleteResult,
    InterfaceEntry,
    InterfaceHasPendingChangesArgs,
    InterfaceHasPendingChangesResult,
    InterfaceIpInUseArgs,
    InterfaceIPInUseItem,
    InterfaceIPInUseOptions,
    InterfaceIpInUseResult,
    InterfaceLacpduRateChoices,
    InterfaceLacpduRateChoicesArgs,
    InterfaceLacpduRateChoicesResult,
    InterfaceLagPortsChoicesArgs,
    InterfaceLagPortsChoicesResult,
    InterfaceLagSupportedProtocolsArgs,
    InterfaceLagSupportedProtocolsResult,
    InterfaceNetworkConfigToBeRemovedArgs,
    InterfaceNetworkConfigToBeRemovedResult,
    InterfaceRollbackArgs,
    InterfaceRollbackResult,
    InterfaceSaveNetworkConfigArgs,
    InterfaceSaveNetworkConfigResult,
    InterfaceServicesRestartedOnSyncArgs,
    InterfaceServicesRestartedOnSyncItem,
    InterfaceServicesRestartedOnSyncResult,
    InterfaceUpdate,
    InterfaceUpdateArgs,
    InterfaceUpdateResult,
    InterfaceVlanParentInterfaceChoicesArgs,
    InterfaceVlanParentInterfaceChoicesResult,
    InterfaceWebsocketInterfaceArgs,
    InterfaceWebsocketInterfaceResult,
    InterfaceWebsocketLocalIpArgs,
    InterfaceWebsocketLocalIpResult,
    InterfaceXmitHashPolicyChoices,
    InterfaceXmitHashPolicyChoicesArgs,
    InterfaceXmitHashPolicyChoicesResult,
    QueryOptions,
)
from middlewared.common.listen import ListenDelegate
from middlewared.service import CallError, GenericCRUDService, private
from middlewared.utils.types import AuditCallback

from .choices import bridge_members_choices, choices, lag_ports_choices, vlan_parent_interface_choices
from .configure import get_configured_interfaces
from .crud import InterfaceServicePart, available_fec_modes
from .internal_ifaces import internal_interfaces
from .ip_in_use import ip_in_use
from .link_address import local_macs_to_remote_macs, persist_link_addresses
from .listen import PreparedDelegate, listen_delegates_prepare
from .network_config import network_config_to_be_removed, save_network_config
from .pending import get_datastores

if TYPE_CHECKING:
    from middlewared.api.base.server.app import App
    from middlewared.api.current import QueryOptionsCount, QueryOptionsGet
    from middlewared.main import Middleware

__all__ = ("InterfaceService",)


class InterfaceService(GenericCRUDService[InterfaceEntry, str]):
    _svc_part: InterfaceServicePart

    class Config:
        namespace_alias = "interfaces"
        cli_namespace = "network.interface"
        role_prefix = "NETWORK_INTERFACE"
        entry = InterfaceEntry
        generic = True

    def __init__(self, middleware: Middleware) -> None:
        super().__init__(middleware)
        self._svc_part = InterfaceServicePart(self.context)

    @overload
    async def query(  # type: ignore[overload-overlap]
        self,
        filters: list[Any],
        options: QueryOptionsCount,
    ) -> int: ...

    @overload
    async def query(  # type: ignore[overload-overlap]
        self,
        filters: list[Any],
        options: QueryOptionsGet,
    ) -> InterfaceEntry: ...

    @overload
    async def query(
        self,
        filters: list[Any] | None = None,
        options: QueryOptions | None = None,
    ) -> list[InterfaceEntry]: ...

    async def query(
        self,
        filters: list[Any] | None = None,
        options: QueryOptions | None = None,
    ) -> list[InterfaceEntry] | InterfaceEntry | int:
        """
        Query network interfaces with the standard ``query-filters`` and ``query-options``.

        Set the ``options.extra.retrieve_names_only`` boolean to return only interface names.
        """
        return await self._svc_part.query(filters or [], options or QueryOptions())

    @api_method(
        InterfaceNetworkConfigToBeRemovedArgs,
        InterfaceNetworkConfigToBeRemovedResult,
        roles=["NETWORK_INTERFACE_READ"],
        check_annotations=True,
    )
    def network_config_to_be_removed(
        self,
    ) -> list[Literal["ipv4gateway", "nameserver1", "nameserver2", "nameserver3"]]:
        """Determines which network configuration items will be removed during interface setup.

        On a fresh install of SCALE, DHCP is started for every interface so IP
        addresses/routes could be installed via that program. However, when the
        end-user goes to configure the first interface we tear down all other interfaces
        configs AND delete the default route. We also remove the default route if the
        configured gateway doesn't match the one currently installed in kernel.

        Additionally, this checks for nameserver configurations that exist in the current
        network state but are not configured in the database, indicating they will be
        removed during reconfiguration.

        """
        return network_config_to_be_removed(self.context)

    @api_method(
        InterfaceSaveNetworkConfigArgs,
        InterfaceSaveNetworkConfigResult,
        roles=["NETWORK_INTERFACE_WRITE"],
        check_annotations=True,
    )
    async def save_network_config(self, config: InterfaceSaveNetworkConfigArgs) -> None:
        """Saves network configuration settings to prevent network isolation during interface changes.

        This method provides a path for remediation when interface modifications would remove
        network connectivity. It accepts a configuration object containing network settings
        that will be validated and applied to the global network configuration.

        This makes 2 assumptions:

        1. :doc:`interface.create <api_methods_interface.create>`,
           :doc:`update <api_methods_interface.update>`, or
           :doc:`delete <api_methods_interface.delete>` must have been called
           before calling this method.
        2. This method must be called before :method:`interface.commit` is called.

        This method exists for the predominant scenario for new users:

        1. Fresh install SCALE.
        2. All interfaces start DHCPv4 (v6 is ignored for now).
        3. One of the interfaces receives an IP address.
        4. Along with the IP, the kernel receives a default route
           (by design, of course).
        5. User goes to configure this interface as having a static
           IP address.
        6. As we go through and "commit" the changes, we remove the default
           route because it exists in the kernel FIB but doesn't exist
           in the database.
        7. IF the user is connecting via layer3, then they will lose all
           access to the TrueNAS and never be able to finalize the changes
           to the network because we ripped out the default route which
           is how they were communicating to begin with.

        In the above scenario, we're going to try and prevent this by doing
        the following:

        1. Fresh install SCALE.
        2. All interfaces start DHCPv4.
        3. Default route is received.
        4. User configures an interface.
        5. When user pushes "Test Changes" (:method:`interface.commit`), WebUI will
           call :method:`interface.network_config_to_be_removed`
           BEFORE :method:`interface.commit`.
        6. If :method:`interface.network_config_to_be_removed`
           returns any fields,
           then webUI will open a new modal dialog that gives the end-user
           ample warning describing the situation. Furthermore, the
           modal will allow the user to input a default gateway and nameservers.
        7. If user gives gateway, webUI will call this method providing the info
           and we'll validate accordingly.
        8. OR if user doesn't give gateway, they will need to "confirm" this is
           desired.
        9. The network configuration provided (gateway and nameservers) will be stored
           in the same in-memory cache that we use for storing the interface changes
           and will be rolled back accordingly in this plugin just like everything else.

        There are a few other scenarios where this is beneficial, but the one listed above
        is seen most often by end-users/support team.

        """
        if not self._svc_part.original_datastores:
            raise CallError("There are no pending interface changes.")

        await save_network_config(self.context, config)

    @private
    async def get_datastores(self) -> dict[str, Any]:
        return await get_datastores(self.context)

    @private
    async def get_original_datastores(self) -> dict[str, Any]:
        return self._svc_part.original_datastores

    @api_method(
        InterfaceHasPendingChangesArgs,
        InterfaceHasPendingChangesResult,
        roles=["NETWORK_INTERFACE_WRITE"],
        check_annotations=True,
    )
    async def has_pending_changes(self) -> bool:
        """
        Return whether there are pending interfaces changes to be applied or not.
        """
        return bool(self._svc_part.original_datastores)

    @api_method(
        InterfaceRollbackArgs,
        InterfaceRollbackResult,
        audit="Network interface rollback pending changes",
        roles=["NETWORK_INTERFACE_WRITE"],
        check_annotations=True,
    )
    async def rollback(self) -> None:
        """
        Rollback pending interfaces changes.
        """
        await self._svc_part.rollback()

    @api_method(
        InterfaceCheckinArgs,
        InterfaceCheckinResult,
        roles=["NETWORK_INTERFACE_WRITE"],
        check_annotations=True,
    )
    async def checkin(self) -> None:
        """
        If this method is called after interface changes have been committed and within the checkin timeout,
        then the task that automatically rolls back any interface changes is cancelled and the in-memory snapshot
        of database tables for the various interface tables will be cleared. The idea is that the end-user has
        verified the changes work as intended and need to be committed permanently.
        """
        self._svc_part.checkin(clear_cache=True)

    @api_method(
        InterfaceCancelRollbackArgs,
        InterfaceCancelRollbackResult,
        roles=["NETWORK_INTERFACE_WRITE"],
        check_annotations=True,
    )
    async def cancel_rollback(self) -> None:
        """
        If this method is called after interface changes have been committed and within the checkin timeout,
        then the task that automatically rolls back any interface changes is cancelled and the in-memory snapshot
        of database tables for the various interface tables will NOT be cleared.
        """
        self._svc_part.checkin(clear_cache=False)

    @api_method(
        InterfaceCheckinWaitingArgs,
        InterfaceCheckinWaitingResult,
        roles=["NETWORK_INTERFACE_WRITE"],
        check_annotations=True,
    )
    async def checkin_waiting(self) -> int | None:
        """
        Returns whether we are waiting for the user to check in the applied network changes
        before they are rolled back.
        """
        return self._svc_part.checkin_waiting()

    @api_method(
        InterfaceCommitArgs,
        InterfaceCommitResult,
        audit="Network interface commit pending changes",
        roles=["NETWORK_INTERFACE_WRITE"],
        check_annotations=True,
    )
    async def commit(self, options: InterfaceCommitOptions = InterfaceCommitOptions()) -> None:
        """
        Commit/apply pending interfaces changes.

        Fails if any interface could not be configured, rolling the changes back first when ``rollback`` is set.
        """
        await self._svc_part.commit(options)

    @api_method(
        InterfaceCreateArgs,
        InterfaceCreateResult,
        audit="Network interface create",
        audit_extended=lambda data: data["name"],
        check_annotations=True,
    )
    async def do_create(self, data: InterfaceCreate) -> InterfaceEntry:
        """
        Create virtual interfaces (Link Aggregation, VLAN).

        Create a bridge interface::

            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "interface.create",
                "params": [{
                    "name": "br0",
                    "type": "BRIDGE",
                    "bridge_members": ["enp0s3", "enp0s4"],
                    "aliases": ["192.168.0.10"]
                }]
            }

        Create a link aggregation interface that has multiple IP addresses in multiple subnets::

            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "interface.create",
                "params": [{
                    "name": "bond0",
                    "type": "LINK_AGGREGATION",
                    "lag_protocol": "LACP",
                    "lag_ports": ["enp0s8", "enp0s9"],
                    "aliases": ["192.168.0.20/30", "192.168.1.20/30"]
                }]
            }

        Create a DHCP-enabled VLAN interface::

            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "interface.create",
                "params": [{
                    "name": "vlan0",
                    "type": "VLAN",
                    "vlan_parent_interface": "enp0s10",
                    "vlan_tag": 10,
                    "vlan_pcp": 4,
                    "ipv4_dhcp": true,
                    "ipv6_auto": true
                }]
            }
        """
        return await self._svc_part.do_create(data)

    @api_method(
        InterfaceUpdateArgs,
        InterfaceUpdateResult,
        audit="Network interface update",
        audit_callback=True,
        check_annotations=True,
    )
    async def do_update(self, audit_callback: AuditCallback, id_: str, data: InterfaceUpdate) -> InterfaceEntry:
        """
        Update Interface of ``id``.

        Update network interface static IP::

            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "interface.update",
                "params": ["enp0s3", {"aliases": ["192.168.0.10"]}]
            }
        """
        return await self._svc_part.do_update(audit_callback, id_, data)

    @api_method(
        InterfaceDeleteArgs,
        InterfaceDeleteResult,
        audit="Network interface delete",
        audit_callback=True,
        check_annotations=True,
    )
    async def do_delete(self, audit_callback: AuditCallback, id_: str) -> str:
        """
        Delete Interface of ``id``.
        """
        return await self._svc_part.do_delete(audit_callback, id_)

    @api_method(
        InterfaceWebsocketLocalIpArgs,
        InterfaceWebsocketLocalIpResult,
        roles=["NETWORK_INTERFACE_READ"],
        pass_app=True,
        check_annotations=True,
    )
    async def websocket_local_ip(self, app: App) -> IPvAnyAddress | None:
        """Returns the local ip address for this websocket session."""
        try:
            return app.origin.loc_addr
        except AttributeError:
            return None

    @api_method(
        InterfaceWebsocketInterfaceArgs,
        InterfaceWebsocketInterfaceResult,
        roles=["NETWORK_INTERFACE_READ"],
        pass_app=True,
        check_annotations=True,
    )
    async def websocket_interface(self, app: App) -> InterfaceEntry | None:
        """
        Returns the interface this websocket is connected to.
        """
        local_ip = await self.websocket_local_ip(app)
        if local_ip is None:
            return None

        for iface in await self.query():
            if any(alias.address == local_ip for alias in [*iface.aliases, *iface.state.aliases]):
                return iface

        return None

    @api_method(
        InterfaceXmitHashPolicyChoicesArgs,
        InterfaceXmitHashPolicyChoicesResult,
        authorization_required=False,
        check_annotations=True,
    )
    async def xmit_hash_policy_choices(self) -> InterfaceXmitHashPolicyChoices:
        """
        Available transmit hash policies for the LACP or LOADBALANCE
        lagg type interfaces.
        """
        return InterfaceXmitHashPolicyChoices(LAYER2="LAYER2", LAYER2_3="LAYER2+3", LAYER3_4="LAYER3+4")

    @api_method(
        InterfaceLacpduRateChoicesArgs,
        InterfaceLacpduRateChoicesResult,
        authorization_required=False,
        check_annotations=True,
    )
    async def lacpdu_rate_choices(self) -> InterfaceLacpduRateChoices:
        """
        Available lacpdu rate policies for the LACP lagg type interfaces.
        """
        return InterfaceLacpduRateChoices(SLOW="SLOW", FAST="FAST")

    @api_method(
        InterfaceLagSupportedProtocolsArgs,
        InterfaceLagSupportedProtocolsResult,
        authorization_required=False,
        check_annotations=True,
    )
    async def lag_supported_protocols(self) -> list[Literal["LACP", "FAILOVER", "LOADBALANCE"]]:
        """
        Returns the link aggregation protocols that :method:`interface.create` and :method:`interface.update`
        accept for a bond.
        """
        return ["LACP", "FAILOVER", "LOADBALANCE"]

    @api_method(
        InterfaceAvailableFecModesArgs,
        InterfaceAvailableFecModesResult,
        roles=["NETWORK_INTERFACE_READ"],
        check_annotations=True,
    )
    def available_fec_modes(self, id_: str) -> list[FecModeName]:
        """
        Returns FEC modes supported by interface ``id``.

        Returns an empty list if the interface does not exist or does not support FEC.
        """
        return available_fec_modes(self.context, id_)

    @api_method(InterfaceChoicesArgs, InterfaceChoicesResult, roles=["NETWORK_INTERFACE_READ"], check_annotations=True)
    async def choices(self, options: InterfaceChoicesOptions = InterfaceChoicesOptions()) -> dict[str, str]:
        """
        Choices of available network interfaces.
        """
        return await choices(self.context, options)

    @api_method(
        InterfaceBridgeMembersChoicesArgs,
        InterfaceBridgeMembersChoicesResult,
        roles=["NETWORK_INTERFACE_READ"],
        check_annotations=True,
    )
    async def bridge_members_choices(self, id_: str | None = None) -> dict[str, str]:
        """Return available interface choices that can be added to a ``br`` (bridge) interface."""
        return await bridge_members_choices(self.context, id_)

    @api_method(
        InterfaceLagPortsChoicesArgs,
        InterfaceLagPortsChoicesResult,
        roles=["NETWORK_INTERFACE_READ"],
        check_annotations=True,
    )
    async def lag_ports_choices(self, id_: str | None = None) -> dict[str, str]:
        """
        Return available interface choices that can be added to a ``bond`` (lag) interface.
        """
        return await lag_ports_choices(self.context, id_)

    @api_method(
        InterfaceVlanParentInterfaceChoicesArgs,
        InterfaceVlanParentInterfaceChoicesResult,
        roles=["NETWORK_INTERFACE_READ"],
        check_annotations=True,
    )
    async def vlan_parent_interface_choices(self) -> dict[str, str]:
        """
        Return available interface choices for ``vlan_parent_interface`` attribute.
        """
        return await vlan_parent_interface_choices(self.context)

    @api_method(InterfaceIpInUseArgs, InterfaceIpInUseResult, roles=["NETWORK_INTERFACE_READ"], check_annotations=True)
    def ip_in_use(self, options: InterfaceIPInUseOptions = InterfaceIPInUseOptions()) -> list[InterfaceIPInUseItem]:
        """Get all IPv4 / IPv6 from all valid interfaces."""
        return ip_in_use(self.context, options)

    @api_method(
        InterfaceServicesRestartedOnSyncArgs,
        InterfaceServicesRestartedOnSyncResult,
        roles=["NETWORK_INTERFACE_READ"],
        check_annotations=True,
    )
    async def services_restarted_on_sync(self) -> list[InterfaceServicesRestartedOnSyncItem]:
        """
        Returns which services will be set to listen on 0.0.0.0 (and, thus, restarted) on sync.

        Example result::

            [
                // Samba service will be set ot listen on 0.0.0.0 and restarted because it was set up to listen on
                // 192.168.0.1 which is being removed.
                {"type": "SYSTEM_SERVICE", "service": "cifs", "ips": ["192.168.0.1"]},
            ]
        """
        return [
            validate(InterfaceServicesRestartedOnSyncItem, {**await pd.delegate.repr(pd.state), "ips": pd.addresses})
            for pd in await self.listen_delegates_prepare()
        ]

    @private
    def register_listen_delegate(self, delegate: ListenDelegate[Any]) -> None:
        self._svc_part.listen_delegates.append(delegate)

    @private
    async def listen_delegates_prepare(self) -> list[PreparedDelegate]:
        return await listen_delegates_prepare(self.context, self._svc_part.listen_delegates)

    @private
    async def internal_interfaces(self) -> list[str]:
        return await internal_interfaces(self.context)

    @private
    async def get_configured_interfaces(self) -> list[str]:
        return await get_configured_interfaces(self.context)

    @private
    async def sync(self, wait_dhcp: int | None = None) -> list[str]:
        return await self._svc_part.sync(wait_dhcp)

    @private
    async def persist_link_addresses(self) -> None:
        await persist_link_addresses(self.context)

    @private
    async def local_macs_to_remote_macs(self) -> dict[str, str]:
        return await local_macs_to_remote_macs(self.context)
