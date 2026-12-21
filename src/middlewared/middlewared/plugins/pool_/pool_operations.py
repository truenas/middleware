import errno

from truenas_pylibzfs import ZFSError, ZFSException

from middlewared.api import api_method
from middlewared.api.current import (
    PoolScrubArgs,
    PoolScrubResult,
    PoolUpgradeArgs,
    PoolUpgradeResult,
)
from middlewared.plugins.zpool import upgrade_zpool_impl
from middlewared.service import Service, job
from middlewared.service_exception import ValidationError


class PoolService(Service):

    class Config:
        cli_namespace = 'storage.pool'
        event_send = False

    @api_method(PoolScrubArgs, PoolScrubResult, roles=['POOL_WRITE'])
    @job(transient=True)
    async def scrub(self, job, oid, action):
        """
        Performs a scrub action to pool of ``id``.

        Start scrub on pool of id 1::

            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "pool.scrub",
                "params": [1, "START"]
            }
        """
        pool = await self.middleware.call('pool.get_instance', oid)
        return await job.wrap(await self.middleware.call('pool.scrub.scrub', pool['name'], action))

    @api_method(
        PoolUpgradeArgs,
        PoolUpgradeResult,
        pass_thread_local_storage=True,
        roles=['POOL_WRITE']
    )
    def upgrade(self, tls, oid):
        """
        Upgrade pool of ``id`` to latest version with all feature flags.

        Queries the database for the pool matching the given ``id``, then
        enables all supported ZFS feature flags on the pool. This is a
        one-way operation and cannot be reversed. Once upgraded, the pool
        will not be importable on systems running older ZFS versions that
        do not support the newly enabled features.

        Raises a ``ValidationError`` if no pool matches the given ``id`` or
        if the pool is not currently imported.
        """
        pool = self.middleware.call_sync(
            'datastore.query', 'storage.volume', [['id', '=', oid]]
        )
        if not pool:
            raise ValidationError(
                'pool.upgrade',
                f'pool with database id {oid!r} does not exist',
                errno.ENOENT
            )

        pname = pool[0]['vol_name']
        try:
            upgrade_zpool_impl(tls.lzh, pname)
        except ZFSException as e:
            if e.code == ZFSError.EZFS_NOENT:
                raise ValidationError(
                    'pool.upgrade',
                    f'pool {pname!r} is not imported',
                    errno.ENOENT
                )
            raise
        else:
            self.call_sync2(self.s.alert.oneshot_delete, 'PoolUpgraded', pname)
            self.middleware.call_sync('zpool.send_change_event', pname, 'CHANGED')
            return True
