from truenas_pynetif.interface import CLONED_PREFIXES
from truenas_pynetif.utils import INTERNAL_INTERFACES

from middlewared.common.license_reconcile import LicenseReconcileAction, LicenseReconcileDelegate
from middlewared.service import ServiceContext

from .interface.sync import sync_interface_impl


async def configure_http_proxy(middleware, *args, **kwargs):
    """
    Configure the `http_proxy` and `https_proxy` environment vars
    from the database.
    """
    gc = await middleware.call('datastore.config', 'network.globalconfiguration')
    http_proxy = gc['gc_httpproxy']
    update = {
        'http_proxy': http_proxy,
        'https_proxy': http_proxy,
    }
    await middleware.call('core.environ_update', update)


def udevd_ifnet_hook(middleware, data):
    """
    This hook is called on udevd interface type events. It's purpose
    is to:
        1. if this is a physical interface being added
            (all other interface types are ignored)
        2. remove any IPs on said interface if they dont
            exist in the db and/or start dhcp on it
        3. OR add any IPs on said interface if they exist
            in the db
    """
    if data.get('SUBSYSTEM') != 'net' and data.get('ACTION') != 'add':
        return

    iface = data.get('INTERFACE')
    ignore = CLONED_PREFIXES + INTERNAL_INTERFACES
    if iface is None or iface.startswith(ignore):
        # if the udevd event for the interface doesn't have a name
        # or if the interface startswith CLONED_PREFIXES, then we
        # return since we only care about physical interfaces that
        # are hot-plugged into the system.
        return

    platform, node_position = middleware.call_sync('failover.ha_mode')
    if iface == 'ntb0' and platform == 'LAJOLLA2' and node_position == 'B':
        # The f-series platform is an AMD system. This means it's using a different
        # driver for the ntb heartbeat interface (AMD vs Intel). The AMD ntb driver
        # operates subtly differently than the Intel driver. If the A controller
        # is rebooted, the B controllers ntb0 interface is hot-plugged (i.e. removed).
        # When the A controller comes back online, the ntb0 interface is hot-plugged
        # (i.e. added). For this platform we need to re-add the ip address.
        middleware.call_sync('failover.internal_interface.sync', 'ntb0', '169.254.10.2')
        return

    ignore = middleware.call_sync2(middleware.services.interface.internal_interfaces)
    if any((i.startswith(iface) for i in ignore)):
        return

    sync_interface_impl(
        ServiceContext(middleware, middleware.logger),
        iface,
        node_position
    )


async def __activate_service_announcements(middleware, event_type, args):
    await middleware.call2(middleware.services.network.configuration.toggle_announcement)


class DiscoveryLicenseReconcileDelegate(LicenseReconcileDelegate):
    name = 'discovery'
    etc_groups = ('discovery',)
    service = 'discovery'
    action = LicenseReconcileAction.RELOAD
    order = 20


async def setup(middleware):
    middleware.event_register(
        'network.config', 'Sent on network configuration changes.', roles=['NETWORK_GENERAL_READ'],
    )

    # Configure http proxy on startup and on network.config events
    middleware.create_task(configure_http_proxy(middleware))
    middleware.event_subscribe('network.config', configure_http_proxy)
    middleware.event_subscribe('system.ready', __activate_service_announcements)
    middleware.register_hook('udev.net', udevd_ifnet_hook, inline=True)

    await middleware.call2(
        middleware.services.truenas.license.register_reconcile_delegate,
        DiscoveryLicenseReconcileDelegate(),
    )

    # Only run DNS sync in the first run. This avoids calling the routine again
    # on middlewared restart.
    if not await middleware.call('system.ready'):
        try:
            await middleware.call('dns.sync')
        except Exception:
            middleware.logger.error('Failed to setup DNS', exc_info=True)
