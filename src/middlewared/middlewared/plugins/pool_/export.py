import errno
import itertools
import os
import shutil

from middlewared.api import api_method
from middlewared.api.current import PoolExportArgs, PoolExportResult
from middlewared.plugins.zfs.resource_processes_utils import processes_using_dataset_tree
from middlewared.service import CallError, job, private, Service, ValidationError
from middlewared.utils.asyncio_ import asyncio_map
from middlewared.utils.filesystem import attrs as fs_attrs


class PoolService(Service):

    class Config:
        cli_namespace = 'storage.pool'
        event_send = False

    @private
    def cleanup_after_export(self, poolinfo, opts):
        try:
            contents = []
            if opts['destroy'] and opts['cascade']:
                with os.scandir(poolinfo['path']) as entries:
                    contents = [entry.name for entry in itertools.islice(entries, 2)]
            if contents:
                if len(contents) == 1 and contents[0] in ('ix-applications', 'ix-apps'):
                    # This means:
                    #   1. zpool was destroyed (disks were wiped)
                    #   2. end-user chose to delete all share configuration associated
                    #       to said zpool
                    #   3. somehow ix-applications was the only top-level directory that
                    #       got left behind
                    #
                    # Since all 3 above are true, then we just need to remove this directory
                    # so we don't leave dangling directory(ies) in /mnt.
                    # (i.e. it'll leave something like /mnt/tank/ix-application/blah)
                    shutil.rmtree(poolinfo['path'])
            else:
                # remove top-level directory for zpool (i.e. /mnt/tank (ONLY if it's empty))
                os.rmdir(poolinfo['path'])
        except FileNotFoundError:
            # means the pool was exported and the path where the
            # root dataset (zpool) was mounted was removed
            return
        except Exception:
            self.logger.warning('Failed to remove remaining directories after export', exc_info=True)

    async def _destroy_pool_attachments(self, path, options, destroyed):
        """
        Let the attachment delegates discard configuration whose data went away with the pool.

        Deliberately not folded into the `delete`/`disable` loop in `export`: that has to run before
        the zpool is destroyed so the datasets are released, whereas discarding configuration is
        only safe once the data it describes is confirmed unrecoverable. Everything in between --
        the `pool.pre_export` hook, `kill_processes`, and the destroy itself -- can abort the job
        with the pool still fully intact.

        `cascade` still decides whether configuration may be discarded at all; `destroyed` on its
        own does not, because destroying an OFFLINE pool leaves it untouched on its disks.
        """
        if not (options['cascade'] and destroyed):
            return

        for delegate in await self.middleware.call('pool.dataset.get_attachment_delegates_for_stop'):
            # The pool is already gone, so a delegate failure here must not fail the export job
            try:
                await delegate.destroy(path)
            except Exception:
                self.logger.error(
                    '%s: failed to clean up attachments after the pool was destroyed',
                    delegate.name, exc_info=True,
                )

    @api_method(PoolExportArgs, PoolExportResult, audit="Pool Export", audit_callback=True, roles=['POOL_WRITE'])
    @job(lock='pool_export')
    async def export(self, job, audit_callback, oid, options):
        """
        Export pool of `id`.

        `cascade` will delete all attachments of the given pool (`pool.attachments`).
        `restart_services` will restart services that have open files on given pool.
        `destroy` will also PERMANENTLY destroy the pool/data.

        .. examples(websocket)::

          Export pool of id 1.

            :::javascript
            {
                "id": "6841f242-840a-11e6-a437-00e04d680384",
                "msg": "method",
                "method": "pool.export,
                "params": [1, {
                    "cascade": true,
                    "destroy": false
                }]
            }

        If this is an HA system and failover is enabled and the last zpool is
        exported/disconnected, then this will raise EOPNOTSUPP. Failover must
        be disabled before exporting the last zpool on the system.
        """
        pool = await self.middleware.call('pool.get_instance', oid)
        audit_callback(pool['name'])
        root_ds = await self.middleware.call('pool.dataset.query', [['id', '=', pool['name']]])
        if (
                root_ds and
                root_ds[0]['locked'] and
                await self.middleware.run_in_thread(os.path.exists, root_ds[0]['mountpoint'])
        ):
            # We should be removing immutable flag in this case if the path exists
            await self.middleware.run_in_thread(
                fs_attrs.set_zfs_file_attributes_dict,
                root_ds[0]['mountpoint'],
                {'immutable': False},
            )

        pool_count = await self.middleware.call('pool.query', [], {'count': True})
        if pool_count == 1 and await self.middleware.call('failover.licensed'):
            if not (await self.middleware.call('failover.config'))['disabled']:
                raise CallError('Disable failover before exporting last pool on system.', errno.EOPNOTSUPP)

        enable_on_import_key = f'pool:{pool["name"]}:enable_on_import'
        enable_on_import = {}
        if not options['cascade']:
            if await self.call2(self.s.keyvalue.has_key, enable_on_import_key):
                enable_on_import = await self.call2(self.s.keyvalue.get, enable_on_import_key)

        for i, delegate in enumerate(await self.middleware.call('pool.dataset.get_attachment_delegates_for_stop')):
            job.set_progress(
                i, f'{"Deleting" if options["cascade"] else "Disabling"} pool attachments: {delegate.title}')

            attachments = await delegate.query(pool['path'], True)
            if attachments:
                if options["cascade"]:
                    await delegate.delete(attachments)
                else:
                    await delegate.disable(attachments)
                    enable_on_import[delegate.name] = list(
                        set(enable_on_import.get(delegate.name, [])) |
                        {
                            attachment['id'] if isinstance(attachment, dict) else attachment.id
                            for attachment in attachments
                        }
                    )

        if enable_on_import:
            await self.call2(self.s.keyvalue.set, enable_on_import_key, enable_on_import)
        else:
            await self.call2(self.s.keyvalue.delete, enable_on_import_key)

        job.set_progress(20, 'Terminating processes that are using this pool')
        try:
            await self.middleware.call('pool.dataset.kill_processes', pool['name'],
                                       options.get('restart_services', False))
        except ValidationError as e:
            if e.errno == errno.ENOENT:
                # Dataset might not exist (e.g. pool is not decrypted), this is not an error
                pass
            else:
                raise

        await self.middleware.call('iscsi.global.terminate_luns_for_pool', pool['name'])

        job.set_progress(30, 'Running pre-export actions')
        disks = await self.middleware.call('pool.get_disks', oid)

        await self.middleware.call_hook('pool.pre_export', pool=pool['name'], options=options, job=job)

        if pool['status'] != 'OFFLINE':
            # NFS clients' locks and state keep files open after their shares are gone. Not with a local holder: the
            # export fails anyway, and kill_processes above looks only at the pool's root filesystem. Nor when that
            # cannot be told.
            try:
                held_locally = bool(
                    await self.middleware.run_in_thread(processes_using_dataset_tree, self.context, pool['name'])
                )
            except Exception:
                self.logger.warning('%s: failed to look for local holders of the pool', pool['name'], exc_info=True)
                held_locally = True
            if not held_locally:
                await self.middleware.call('nfs.release_dataset_filesystems', pool['name'])

        # Whether the pool's data is really gone by the end of this job. `options['destroy']` alone
        # does not answer that: an OFFLINE pool is not imported, so it is neither destroyed nor
        # wiped and its contents survive on the disks. This is what gates
        # `_destroy_pool_attachments` below, because a delegate that discards configuration on the
        # strength of the data being unrecoverable cannot key off the requested option.
        destroyed = False

        if pool['status'] == 'OFFLINE':
            # Pool exists only in database, it's not imported
            pass
        elif options['destroy']:
            destroyed = True
            job.set_progress(60, 'Destroying pool')
            await self.middleware.call('zfs.pool.delete', pool['name'])

            disks_to_clean = disks + [
                vdev['disk']
                for vdev in await self.middleware.call('pool.flatten_topology', pool['topology'])
                if vdev['type'] == 'DISK' and vdev['disk'] is not None and vdev['disk'] not in disks
            ]

            async def unlabel(disk):
                wipe_job = await self.middleware.call(
                    'disk.wipe', disk, 'QUICK', False
                )
                await wipe_job.wait()
                if wipe_job.error:
                    self.logger.warning('Failed to wipe disk %r: {%r}', disk, wipe_job.error)

            job.set_progress(80, 'Cleaning disks')
            await asyncio_map(unlabel, disks_to_clean, limit=16)

            if await self.middleware.call('failover.licensed'):
                try:
                    await self.middleware.call('failover.call_remote', 'disk.retaste', [],
                                               {'raise_connect_error': False})
                except Exception:
                    self.logger.warning('Failed to retaste disks on standby controller', exc_info=True)

            job.set_progress(85, 'Syncing disk changes')
            djob = await self.middleware.call('disk.sync_all')
            await djob.wait()
            if djob.error:
                self.logger.warning('Failed syncing all disks: %r', djob.error)
        else:
            job.set_progress(80, 'Exporting pool')
            await self.middleware.call('zfs.pool.export', pool['name'])

        job.set_progress(90, 'Cleaning up after export')
        await self.middleware.run_in_thread(self.cleanup_after_export, pool, options)

        await self.middleware.call('datastore.delete', 'storage.volume', oid)
        await self.middleware.call(
            'pool.dataset.delete_encrypted_datasets_from_db',
            [['OR', [['name', '=', pool['name']], ['name', '^', f'{pool["name"]}/']]]],
        )
        await self.middleware.call_hook('dataset.post_delete', pool['name'])

        # scrub needs to be regenerated in crontab
        await (await self.middleware.call('service.control', 'RESTART', 'cron')).wait(raise_error=True)

        await self._destroy_pool_attachments(pool['path'], options, destroyed)

        await self.middleware.call_hook('pool.post_export', pool=pool['name'], options=options)
        self.middleware.send_event('pool.query', 'REMOVED', id=oid)
        await self.middleware.call('zpool.send_removed_event', oid)
