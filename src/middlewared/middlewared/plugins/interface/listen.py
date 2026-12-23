from __future__ import annotations

from typing import TYPE_CHECKING, Any, NamedTuple

from middlewared.common.listen import ListenDelegate
from middlewared.service import ServiceContext

if TYPE_CHECKING:
    from middlewared.main import Middleware


class PreparedDelegate(NamedTuple):
    delegate: ListenDelegate[Any]
    state: Any
    addresses: list[str]


PRE_SYNC_LISTEN_DELEGATES: list[PreparedDelegate] = []
POST_ROLLBACK_LISTEN_DELEGATES: list[PreparedDelegate] = []


async def listen_delegates_prepare(ctx: ServiceContext, delegates: list[ListenDelegate[Any]]) -> list[PreparedDelegate]:
    """Return the delegates that listen on a removed address.

    The pending interface changes remove the address.
    """
    original_datastores = await ctx.call2(ctx.s.interface.get_original_datastores)
    if not original_datastores:
        return []

    datastores = await ctx.call2(ctx.s.interface.get_datastores)

    old_addresses = collect_addresses(original_datastores)
    addresses = collect_addresses(datastores)
    gone_addresses = old_addresses - addresses

    result = []
    for delegate in delegates:
        state = await delegate.get_listen_state(list(gone_addresses))
        delegate_addresses = [address for address in gone_addresses if await delegate.listens_on(state, address)]
        if delegate_addresses:
            result.append(PreparedDelegate(delegate, state, delegate_addresses))

    return result


def collect_addresses(datastores: dict[str, Any]) -> set[str]:
    addresses = set()
    for iface in datastores["interfaces"]:
        addresses.add(iface["int_address"])
        addresses.add(iface["int_address_b"])
        addresses.add(iface["int_vip"])
    for alias in datastores["alias"]:
        addresses.add(alias["alias_address"])
        addresses.add(alias["alias_address_b"])
        addresses.add(alias["alias_vip"])
    addresses.discard("")
    addresses.discard(None)
    return addresses


async def interface_pre_sync(middleware: Middleware) -> None:
    PRE_SYNC_LISTEN_DELEGATES[:] = await middleware.call2(middleware.services.interface.listen_delegates_prepare)


async def interface_post_sync(middleware: Middleware) -> None:
    if POST_ROLLBACK_LISTEN_DELEGATES:
        for pd in POST_ROLLBACK_LISTEN_DELEGATES:
            middleware.logger.info("Restoring listen IPs on delegate %r: %r", pd.delegate, pd.state)
            middleware.create_task(pd.delegate.set_listen_state(pd.state))

        POST_ROLLBACK_LISTEN_DELEGATES[:] = []
        return

    for pd in PRE_SYNC_LISTEN_DELEGATES:
        middleware.logger.info(
            "Resetting listen IPs on delegate %r because %r addresses were removed", pd.delegate, pd.addresses
        )
        middleware.create_task(pd.delegate.reset_listens(pd.state))


async def interface_post_rollback(middleware: Middleware) -> None:
    POST_ROLLBACK_LISTEN_DELEGATES[:] = PRE_SYNC_LISTEN_DELEGATES.copy()


async def setup(middleware: Middleware) -> None:
    middleware.register_hook("interface.pre_sync", interface_pre_sync, sync=True)
    middleware.register_hook("interface.post_sync", interface_post_sync, sync=True)
    middleware.register_hook("interface.post_rollback", interface_post_rollback, sync=True)
