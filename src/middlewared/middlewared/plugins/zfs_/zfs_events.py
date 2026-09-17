import asyncio
from collections import defaultdict
from dataclasses import dataclass
import threading

from middlewared.alert.base import (
    AlertCategory,
    AlertClassConfig,
    AlertLevel,
    NonDataclassAlertClass,
    OneShotAlertClass,
)
from middlewared.alert.source.pools import PoolUpgradedAlert
from middlewared.plugins.pool_.utils import pool_scan_view
from middlewared.plugins.zfs.utils import has_internal_path
from middlewared.utils.threading import start_daemon_thread
from middlewared.utils.zfs import query_imported_fast_impl
from middlewared.utils.zfs.event import (
    ZfsChecksumErrorEvent,
    ZfsConfigSyncEvent,
    ZfsDataErrorEvent,
    ZfsEvent,
    ZfsHistoryEvent,
    ZfsIoErrorEvent,
    ZfsPoolDestroyEvent,
    ZfsPoolImportEvent,
    ZfsResilverFinishEvent,
    ZfsResilverStartEvent,
    ZfsScrubAbortEvent,
    ZfsScrubFinishEvent,
    ZfsScrubStartEvent,
    ZfsStateChangeEvent,
    ZfsVdevClearEvent,
)

CACHE_POOLS_STATUSES = 'system.system_health_pools'
VOLUME_STATUS_ALERTS = 'VolumeStatusAlerts'

SCAN_THREADS = {}


class ScanWatch:

    def __init__(self, middleware, pool):
        self.middleware = middleware
        self.pool = pool
        self._cancel = threading.Event()

    def run(self):
        while not self._cancel.wait(2):
            scan = self.get_scan()
            if scan is None:
                break
            if scan['state'] == 'SCANNING':
                self.send_scan(scan)
            elif scan['state'] == 'FINISHED':
                # Since this thread finishes on scrub/resilver end the event is sent
                # on devd event arrival
                break

    def get_scan(self):
        return pool_scan_view(self.middleware.call_sync('zpool.scan_impl', self.pool))

    def send_scan(self, scan=None):
        if not scan:
            scan = self.get_scan()
            if scan is None:
                return

        self.middleware.send_event('pool.scan', 'CHANGED', fields={
            'scan': scan,
            'name': self.pool,
        })

    def cancel(self):
        self._cancel.set()


@dataclass(kw_only=True)
class ScrubNotStartedAlert(OneShotAlertClass):
    pool: str
    text: str

    config = AlertClassConfig(
        category=AlertCategory.TASKS,
        level=AlertLevel.WARNING,
        title="Scrub Failed to Start",
        text="%(text)s.",
        deleted_automatically=False,
    )

    @classmethod
    def key_from_args(cls, args):
        return args["pool"]


class ScrubStartedAlert(NonDataclassAlertClass[str], OneShotAlertClass):
    config = AlertClassConfig(
        category=AlertCategory.TASKS,
        level=AlertLevel.INFO,
        title="Scrub Started",
        text="Scrub of pool %r has started. Performance may be degraded during this time.",
    )


async def resilver_scrub_start(middleware, pool_name):
    if not pool_name:
        return
    if pool_name in SCAN_THREADS:
        return
    scanwatch = ScanWatch(middleware, pool_name)
    SCAN_THREADS[pool_name] = scanwatch
    start_daemon_thread(name=f"zfs_scan_{pool_name[:6]}", target=scanwatch.run)


async def resilver_scrub_stop_abort(middleware, pool_name):
    if not pool_name:
        return
    scanwatch = SCAN_THREADS.pop(pool_name, None)
    if not scanwatch:
        return
    await middleware.run_in_thread(scanwatch.cancel)

    # Send the last event with SCRUB/RESILVER as FINISHED
    await middleware.run_in_thread(scanwatch.send_scan)


async def scrub_finished(middleware, pool_name):
    await middleware.call2(middleware.services.alert.oneshot_delete, 'ScrubStarted', pool_name)


async def retrieve_pool_from_db(middleware, pool_name):
    pool = await middleware.call('pool.query', [['name', '=', pool_name]])
    if not pool:
        # If we have no record of the pool, let's skip sending any event please
        return
    return pool[0]


POOL_ALERTS_LOCKS = defaultdict(asyncio.Lock)


async def create_pool_upgraded_alert(middleware, pool_name):
    """Create a PoolUpgraded alert if the pool exists and has available feature flag upgrades."""
    if pool_name == await middleware.call2(middleware.services.boot.pool_name):
        # We don't want this alert for the boot pool as it has certain features disabled by design
        return

    found = await middleware.call('datastore.query', 'storage.volume', [['vol_name', '=', pool_name]])
    if not found:
        return

    try:
        if not await middleware.call('pool.is_upgraded', found[0]['id']):
            await middleware.call2(middleware.services.alert.oneshot_create, PoolUpgradedAlert(pool_name))
    except Exception:
        pass


async def zfs_events(middleware, event: ZfsEvent):
    if isinstance(event, (ZfsResilverStartEvent, ZfsScrubStartEvent)):
        await resilver_scrub_start(middleware, event.pool)
    elif isinstance(event, (ZfsResilverFinishEvent, ZfsScrubFinishEvent, ZfsScrubAbortEvent)):
        await resilver_scrub_stop_abort(middleware, event.pool)

    if isinstance(event, ZfsScrubFinishEvent):
        await scrub_finished(middleware, event.pool)
    elif isinstance(event, ZfsStateChangeEvent):
        await middleware.call('cache.pop', CACHE_POOLS_STATUSES)
        pool = await retrieve_pool_from_db(middleware, event.pool)
        if not pool:
            return
        # A vdev state change made by ZFS itself (a disk removed, or faulted by the kernel)
        # posts no config_sync, so this is the only event that tells subscribers about it.
        middleware.send_event('pool.query', 'CHANGED', id=pool['id'], fields=pool)
    elif isinstance(event, (ZfsChecksumErrorEvent, ZfsDataErrorEvent, ZfsIoErrorEvent, ZfsVdevClearEvent)):
        await middleware.call('cache.pop', VOLUME_STATUS_ALERTS)
    elif isinstance(event, (ZfsConfigSyncEvent, ZfsPoolImportEvent, ZfsPoolDestroyEvent)):
        pool_name = event.pool
        pool_guid = event.guid

        if pool_name:
            await middleware.call('cache.pop', VOLUME_STATUS_ALERTS)

            if pool_name == await middleware.call2(middleware.services.boot.pool_name):
                # a change was made to the boot drive, so let's re-derive
                # the disk mapping for this pool
                await middleware.call2(middleware.services.boot.refresh_disks)

            async with POOL_ALERTS_LOCKS[pool_name]:
                # The hook is registered with `sync=False` so this code might get executed concurrently for the same
                # `pool_name` if many ZFS events arrive at the same time. This will lead to deletions being scheduled
                # out of order with re-creations.
                if isinstance(event, ZfsPoolImportEvent):
                    await middleware.call2(middleware.services.alert.oneshot_delete, 'PoolUpgraded', pool_name)
                    await create_pool_upgraded_alert(middleware, pool_name)
                elif isinstance(event, ZfsPoolDestroyEvent):
                    await middleware.call2(middleware.services.alert.oneshot_delete, 'PoolUpgraded', pool_name)
                elif isinstance(event, ZfsConfigSyncEvent):
                    if pool_guid and (pool := await retrieve_pool_from_db(middleware, pool_name)):
                        # This event is issued whenever a vdev change is done to a pool
                        # Checking pool_guid ensures that we do not do this on creation/deletion
                        # of pool as we expect the relevant event to be handled from the service
                        # endpoints because there are other operations related to create/delete
                        # which when done, we consider the create/delete operation as complete
                        middleware.send_event('pool.query', 'CHANGED', id=pool['id'], fields=pool)
                        await middleware.call2(middleware.services.zpool.send_change_event, pool_name, 'CHANGED')

                    await middleware.call2(middleware.services.alert.oneshot_delete, 'PoolUpgraded', pool_name)
                    await create_pool_upgraded_alert(middleware, pool_name)
    elif isinstance(event, ZfsHistoryEvent):
        # we need to send events for dataset creation/updating/deletion in case it's done via cli
        event_type = event.history_internal_name
        ds_id = event.history_dsname
        if '@' in ds_id:
            dataset = ds_id.split('@', 1)[0]
            if (
                event_type == 'destroy' and not dataset.split('/')[-1].startswith('%')
                and not has_internal_path(dataset)
            ):
                middleware.send_event('zfs.resource.snapshot.list', 'REMOVED', id=ds_id)
                middleware.send_event('pool.snapshot.query', 'REMOVED', id=ds_id)
            return
        if event_type == 'destroy' and not ds_id.split('/')[-1].startswith('%') and not has_internal_path(ds_id):
            middleware.send_event('zfs.resource.list', 'REMOVED', id=ds_id)
        if has_internal_path(ds_id):
            # We should not raise any event for system internal datasets
            return

        # We are not handling create/changed events because it takes a toll on middleware when we are replicating
        # datasets. We are now handling create/changed events whenever changes are made via our API
        if event_type == 'destroy':
            if ds_id.split('/')[-1].startswith('%'):
                # Ignore deletion of hidden clones such as `%recv` dataset created by replication
                return

            middleware.send_event('pool.dataset.query', 'REMOVED', id=ds_id)

            await middleware.call2(
                middleware.services.zfs.resource.encryption.delete_keys, [
                    ['OR', [['name', '=', event.history_dsname], ['name', '^', f'{event.history_dsname}/']]]
                ]
            )
            await middleware.call_hook('dataset.post_delete', event.history_dsname)


async def remove_outdated_alerts_on_boot(middleware, data):
    if data is None:  # Called by `pool.import_on_boot`
        pools = {pool['name'] for pool in (await middleware.run_in_thread(query_imported_fast_impl)).values()}

        for alert in await middleware.call2(middleware.services.alert.list):
            if alert.klass == 'PoolUpgraded':
                if alert.args not in pools:
                    await middleware.call2(middleware.services.alert.oneshot_delete, 'PoolUpgraded', alert.args)


async def setup(middleware):
    middleware.register_hook('zfs.pool.events', zfs_events, sync=False)

    # middleware does not receive `sysevent.fs.zfs.pool_import` or `sysevent.fs.zfs.config_sync` events on the boot pool
    # import because it happens before middleware is started. We have to manually process these alerts for the boot pool
    pool_name = await middleware.call2(middleware.services.boot.pool_name)
    await middleware.call2(middleware.services.alert.oneshot_delete, 'PoolUpgraded', pool_name)
    await create_pool_upgraded_alert(middleware, pool_name)

    middleware.register_hook('pool.post_import', remove_outdated_alerts_on_boot)
