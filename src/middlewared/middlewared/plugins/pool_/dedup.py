from __future__ import annotations

from typing import TYPE_CHECKING

import truenas_pylibzfs

from middlewared.api import api_method
from middlewared.api.current import (
    PoolDdtPrefetchArgs,
    PoolDdtPrefetchResult,
    PoolDdtPruneArgs,
    PoolDdtPruneOptions,
    PoolDdtPruneResult,
    PoolPrefetchArgs,
    PoolPrefetchResult,
)
from middlewared.service import CallError, Service, ValidationError, job

if TYPE_CHECKING:
    from middlewared.job import Job


class PoolService(Service):

    class Config:
        cli_namespace = 'storage.pool'

    @api_method(
        PoolDdtPruneArgs,
        PoolDdtPruneResult,
        roles=['POOL_WRITE'],
        pass_thread_local_storage=True,
        check_annotations=True,
    )
    @job(lock=lambda args: f'ddt_prune_{args[0].get("pool_name")}')
    def ddt_prune(self, job: Job, tls, options: PoolDdtPruneOptions) -> None:
        """
        Prune DDT entries in pool ``pool_name`` based on the specified options.
        """
        if options.percentage and options.days:
            raise ValidationError('options', 'Percentage or days must be provided, not both')
        if options.percentage is None and options.days is None:
            raise ValidationError('options', 'Percentage or days must be provided')

        try:
            pool = tls.lzh.open_pool(name=options.pool_name)
            if options.days is None:
                pool.ddt_prune(percentage=options.percentage)
            else:
                pool.ddt_prune(days=options.days)
        except truenas_pylibzfs.ZFSException as e:
            raise CallError(f'{e.action}: {e.description}', e.code)

    @api_method(PoolDdtPrefetchArgs, PoolDdtPrefetchResult, roles=['POOL_WRITE'], removed_in='v27')
    @job(lock=lambda args: f'ddt_prefetch_{args[0]}')
    async def ddt_prefetch(self, job, pool_name):
        """
        Prefetch DDT entries in pool ``pool_name``.

        .. versionremoved:: 27
            Use :method:`pool.prefetch` instead, which prefetches both DDT and BRT metadata.
        """
        await self.call2(self.s.zfs.resource.pool.prefetch, pool_name)

    @api_method(PoolPrefetchArgs, PoolPrefetchResult, roles=['POOL_WRITE'])
    @job(lock=lambda args: f'pool_prefetch_{args[0]}')
    async def prefetch(self, job, pool_name):
        """
        Prefetch pool metadata (DDT and BRT) into ARC.

        Loads both the Deduplication Table (DDT) and Block Reference Table (BRT)
        into the ARC to reduce latency of subsequent operations. This is useful
        for warming up the cache before performing operations that benefit from
        having this metadata readily available.

        The DDT tracks deduplication metadata, while the BRT tracks block cloning
        metadata used for efficient copy-on-write operations.
        """
        await self.call2(self.s.zfs.resource.pool.prefetch, pool_name)
