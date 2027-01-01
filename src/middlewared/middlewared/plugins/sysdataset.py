import errno
import filecmp
import json
import os
import shutil
import subprocess
import threading
import uuid

from contextlib import contextmanager, suppress
from pathlib import Path

import middlewared.sqlalchemy as sa

from middlewared.api import api_method
from middlewared.api.current import (
    SystemDatasetEntry, SystemDatasetPoolChoicesArgs, SystemDatasetPoolChoicesResult, SystemDatasetUpdateArgs,
    SystemDatasetUpdateResult, ZFSResourceQuery
)
from middlewared.plugins.config import PWENC_UPLOADED
from middlewared.plugins.system_dataset.encryption import rekey_pwenc_dataset, setup_pwenc_dataset
from middlewared.plugins.system_dataset.hierarchy import SystemDatasetZfsProperties, get_system_dataset_spec
from middlewared.plugins.system_dataset.utils import SYSDATASET_PATH
from middlewared.plugins.pool_.utils import CreateImplArgs, UpdateImplArgs
from middlewared.plugins.zfs.utils import get_encryption_info
from middlewared.service import CallError, ConfigService, ValidationError, ValidationErrors, job, private
from middlewared.service.decorators import pass_thread_local_storage
from middlewared.utils import MIDDLEWARE_RUN_DIR, BOOT_POOL_NAME_VALID
from middlewared.utils.filter_list import filter_list
from truenas_os_pyutils.mount import iter_mountinfo, statmount
from middlewared.utils.pwenc import PWENC_FILE_SECRET
from middlewared.utils.size import format_size
from middlewared.utils.tdb import close_sysdataset_tdb_handles
from middlewared.utils.zfs import query_imported_fast_impl


class SystemDatasetModel(sa.Model):
    __tablename__ = 'system_systemdataset'

    id = sa.Column(sa.Integer(), primary_key=True)
    sys_pool = sa.Column(sa.String(1024))
    sys_uuid = sa.Column(sa.String(32))
    sys_uuid_b = sa.Column(sa.String(32), nullable=True)


class SystemDatasetService(ConfigService):

    class Config:
        datastore = 'system.systemdataset'
        datastore_extend = 'systemdataset.config_extend'
        datastore_prefix = 'sys_'
        cli_namespace = 'system.system_dataset'
        role_prefix = 'DATASET'
        entry = SystemDatasetEntry

    force_pool = None
    sysdataset_release_lock = threading.Lock()

    @private
    def sysdataset_path(self, expected_datasetname=None):
        """
        This function returns either None or SYSDATASET_PATH,
        and is called potentially quite frequently (once per ZFS event
        or pool.dataset.query, etc).

        `None` indicates that there was an issue with filesystem mounted
        at SYSDATASET_PATH. Typically this could indicate a failed migration
        of system dataset or problem importing expected pool for system dataset.
        """
        if expected_datasetname is None:
            db_pool = self.middleware.call_sync(
                'datastore.config',
                'system.systemdataset'
            )['sys_pool']
            pool = self.force_pool or db_pool or self.middleware.call_sync('boot.pool_name')
            ds_name = f'{pool}/.system'
        else:
            ds_name = expected_datasetname

        try:
            mntinfo = statmount(path=SYSDATASET_PATH, as_dict=False)
        except FileNotFoundError:
            self.logger.warning('%s: mountpoint not found', SYSDATASET_PATH)
            return None

        if mntinfo.sb_source != ds_name:
            self.logger.warning('Unexpected dataset mounted at %s, %r present, but %r expected.',
                                SYSDATASET_PATH, mntinfo.sb_source, ds_name)
            return None

        return SYSDATASET_PATH

    @private
    async def config_extend(self, config):
        # Treat empty system dataset pool as boot pool
        config['pool_set'] = bool(config['pool'])
        config['pool'] = self.force_pool or config['pool'] or await self.middleware.call('boot.pool_name')

        config['basename'] = f'{config["pool"]}/.system'

        # Make `uuid` point to the uuid of current node
        uuid_key = 'uuid'
        if await self.middleware.call('failover.node') == 'B':
            uuid_key = 'uuid_b'
            config['uuid'] = config['uuid_b']

        del config['uuid_b']

        if not config['uuid']:
            config['uuid'] = uuid.uuid4().hex
            await self.middleware.call(
                'datastore.update', 'system.systemdataset', config['id'], {uuid_key: config['uuid']}, {'prefix': 'sys_'}
            )

        config['path'] = await self.middleware.run_in_thread(self.sysdataset_path, config['basename'])
        return config

    @private
    async def ensure_standby_uuid(self):
        remote_uuid_key = 'uuid_b'
        if await self.middleware.call('failover.node') == 'B':
            remote_uuid_key = 'uuid'

        local_config = await self.middleware.call('datastore.config', 'system.systemdataset', {'prefix': 'sys_'})
        if local_config[remote_uuid_key]:
            self.logger.debug('We already know the standby controller system dataset UUID')
            return

        remote_config = await self.middleware.call(
            'failover.call_remote', 'datastore.config', ['system.systemdataset', {'prefix': 'sys_'}],
        )
        if not remote_config[remote_uuid_key]:
            self.logger.warning('Standby controller does not yet have the system dataset UUID')
            return

        self.logger.info(f'Setting {remote_uuid_key}={remote_config[remote_uuid_key]!r}')
        await self.middleware.call(
            'datastore.update',
            'system.systemdataset',
            local_config['id'],
            {remote_uuid_key: remote_config[remote_uuid_key]},
            {'prefix': 'sys_'},
        )

    @private
    async def is_boot_pool(self):
        pool = (await self.config())['pool']
        if not pool:
            raise CallError('System dataset pool is not set. This may prevent '
                            'system services from functioning properly.')

        return pool in BOOT_POOL_NAME_VALID

    @api_method(SystemDatasetPoolChoicesArgs, SystemDatasetPoolChoicesResult, roles=['POOL_READ'])
    async def pool_choices(self, include_current_pool):
        """
        Retrieve pool choices which can be used for configuring system dataset.
        """
        boot_pool = await self.middleware.call('boot.pool_name')
        current_pool = (await self.config())['pool']
        valid_pools = await self.middleware.call(
            'systemdataset.query_pools_for_system_dataset'
        )

        pools = [boot_pool]
        if include_current_pool:
            pools.append(current_pool)
        pools.extend(valid_pools)

        return {
            p: p for p in sorted(set(pools))
        }

    @api_method(SystemDatasetUpdateArgs, SystemDatasetUpdateResult)
    @job(lock='sysdataset_update')
    async def do_update(self, job, data):
        """
        Update System Dataset Service Configuration.

        The system dataset cannot move to the boot pool while SMB Spotlight
        search or Webshare search is on.
        """
        data.setdefault('pool_exclude', None)

        config = await self.config()

        new = config.copy()
        new.update(data)

        verrors = ValidationErrors()
        if new['pool'] != config['pool']:
            if new['pool']:
                if error := await self.destination_pool_error(new['pool']):
                    verrors.add('sysdataset_update.pool', error)

                # A pool export passes no pool and can still move the system dataset to the boot pool.
                if new['pool'] in BOOT_POOL_NAME_VALID and (
                    settings := await self.call2(self.s.truesearch.search_settings)
                ):
                    verrors.add(
                        'sysdataset_update.pool',
                        'TrueSearch cannot run with the system dataset on the boot pool. '
                        f'Turn off {" and ".join(settings)} first.',
                    )

        if new['pool']:
            if new['pool'] not in await self.pool_choices(False):
                verrors.add(
                    'sysdataset_update.pool',
                    'The system dataset cannot be placed on this pool.'
                )
        else:
            for pool in await self.middleware.call(
                'systemdataset.query_pools_for_system_dataset', data['pool_exclude']
            ):
                if await self.destination_pool_error(pool):
                    continue

                new['pool'] = pool
                break
            else:
                # If a data pool could not be found, reset it to blank
                # Which will eventually mean its back to boot pool (temporarily)
                new['pool'] = ''

        verrors.check()

        update_dict = {k: v for k, v in new.items() if k in ['pool']}

        await self.middleware.call(
            'datastore.update',
            'system.systemdataset',
            config['id'],
            update_dict,
            {'prefix': 'sys_'}
        )

        new = await self.config()

        if config['pool'] != new['pool']:
            await self.middleware.call('systemdataset.migrate', config['pool'], new['pool'])

        await self.middleware.call('systemdataset.setup', data['pool_exclude'])
        return await self.config()

    @private
    async def destination_pool_error(self, new_pool):
        config = await self.config()
        existing_dataset, new_dataset = None, None
        for i in await self.call2(
            self.s.zfs.resource.query_impl,
            ZFSResourceQuery(paths=[config['basename'], new_pool], properties=['used', 'available'])
        ):
            if i['name'] == config['basename']:
                existing_dataset = i
            elif i['name'] == new_pool:
                new_dataset = i

        if not existing_dataset:
            return
        elif not new_dataset:
            return f'Dataset {new_pool} does not exist'
        else:
            used = existing_dataset['properties']['used']['value']
            available = new_dataset['properties']['available']['value']

        # 1.1 is a safety margin because same files won't
        # take exactly the same amount of space on a different pool
        used = int(used * 1.1)
        if available < used:
            return (
                f'Insufficient disk space available on {new_pool} ({format_size(available)}). '
                f'Need {format_size(used)}'
            )

    @private
    def setup(self, exclude_pool: str | None = None):
        self.middleware.call_hook_sync('sysdataset.setup', data={'in_progress': True})
        try:
            return self.setup_impl(exclude_pool)
        finally:
            self.middleware.call_hook_sync('sysdataset.setup', data={'in_progress': False})

    @private
    def setup_impl(self, exclude_pool):
        self.force_pool = None
        config = self.middleware.call_sync('systemdataset.config')

        boot_pool = self.middleware.call_sync('boot.pool_name')

        # If the system dataset is configured in a data pool we need to make sure it exists.
        # In case it does not we need to use another one.
        pools_in_db = {
            i['vol_name']: i for i in self.middleware.call_sync(
                'datastore.query', 'storage_volume'
            )
        }
        if (
            config['pool'] != boot_pool
            and config['pool'] not in pools_in_db
            and not self.call_sync2(
                self.s.zfs.resource.query_impl, ZFSResourceQuery(paths=[config['pool']], properties=None)
            )
        ):
            # FIXME: this is badddddd. It's a DEADLOCK because this method (setup_impl)
            # is called by sysdataset.update and sysdataset.update calls this method which
            # calls sysdataset.update.......yikes
            self.logger.debug('Pool %r does not exist, moving system dataset to another pool', config['pool'])
            job = self.middleware.call_sync('systemdataset.update', {'pool': None, 'pool_exclude': exclude_pool})
            job.wait_sync(raise_error=True)
            return

        # If we dont have a pool configured in the database try to find the first data pool
        # to put it on.
        if not config['pool_set']:
            if pools := self.query_pools_for_system_dataset(exclude_pool):
                self.logger.debug(
                    'System dataset pool was not set, moving it to first available pool %r',
                    pools[0]
                )
                job = self.middleware.call_sync('systemdataset.update', {'pool': pools[0]})
                job.wait_sync(raise_error=True)
                return

        mntinfo = list(iter_mountinfo())
        if config['pool'] != boot_pool:
            if not any(filter_list(mntinfo, [['mount_source', '=', config['pool']]])):
                ds = self.call_sync2(
                    self.s.zfs.resource.query_impl,
                    ZFSResourceQuery(paths=[config['basename']], properties=['encryption'])
                )
                if not ds:
                    # Pool is not mounted (e.g. HA node B), temporary set up system dataset on the boot pool
                    msg = 'Root dataset for pool %r is not available, and dataset %r does not exist, '
                    msg += 'temporarily setting up system dataset on boot pool'
                    self.logger.debug(msg, config['pool'], config['basename'])
                    self.force_pool = boot_pool
                    config = self.middleware.call_sync('systemdataset.config')
                else:
                    enc = get_encryption_info(ds[0]['properties'])
                    if enc.encrypted and enc.locked and enc.encryption_type != 'passphrase':
                        msg = 'Root dataset for pool %r is not available,'
                        msg += 'temporarily setting up system dataset on boot pool'
                        # Pool is encrypted with a key and is locked
                        self.logger.debug(msg, config['pool'])
                        self.force_pool = boot_pool
                        config = self.middleware.call_sync('systemdataset.config')
                    else:
                        self.logger.debug(
                            'Root dataset for pool %r is not available, but system dataset may be manually '
                            'mounted. Proceeding with normal setup.',
                            config['pool']
                        )

        mounted_pool = mounted = None

        sysds_mntinfo = filter_list(mntinfo, [['mountpoint', '=', '/var/db/system']])
        if sysds_mntinfo:
            mounted_pool = sysds_mntinfo[0]['mount_source'].split('/')[0]

        if mounted_pool and mounted_pool.split('/')[0] != config['pool']:
            self.logger.debug('Abandoning dataset on %r in favor of %r', mounted_pool, config['pool'])
            with self.release_system_dataset():
                self.__umount(mounted_pool, config['uuid'])
                datasets = self.middleware.call_sync('systemdataset.setup_datasets', config['pool'], config['uuid'])
                mounted = self.__mount(datasets)
        else:
            datasets = self.middleware.call_sync('systemdataset.setup_datasets', config['pool'], config['uuid'])

        # refresh our mountinfo in case it changed
        try:
            sysds_mntinfo = [statmount(path=SYSDATASET_PATH)]
        except FileNotFoundError:
            sysds_mntinfo = []

        if not os.path.isdir(SYSDATASET_PATH) and os.path.exists(SYSDATASET_PATH):
            os.unlink(SYSDATASET_PATH)

        os.makedirs(SYSDATASET_PATH, mode=0o755, exist_ok=True)

        ds_mntinfo = filter_list(mntinfo, [['mount_source', '=', config['basename']]])
        if ds_mntinfo:
            acl_enabled = 'POSIXACL' in ds_mntinfo[0]['super_opts'] or 'NFSV4ACL' in ds_mntinfo[0]['super_opts']
        else:
            ds = self.call_sync2(
                self.s.zfs.resource.query_impl,
                ZFSResourceQuery(paths=[config['basename']], properties=['acltype'])
            )
            acl_enabled = ds and ds[0]['properties']['acltype']['raw'] != 'off'

        if acl_enabled:
            self.middleware.call_sync(
                'pool.dataset.update_impl',
                UpdateImplArgs(name=config['basename'], zprops={'acltype': 'off'})
            )

        if mounted is None:
            mounted = self.__mount(datasets)

        corepath = f'{SYSDATASET_PATH}/cores'
        if os.path.exists(corepath):
            if self.call_sync2(self.s.keyvalue.get, 'run_migration', False):
                try:
                    cores = Path(corepath)
                    for corefile in cores.iterdir():
                        corefile.unlink()
                except Exception:
                    self.logger.warning("Failed to clear old core files.", exc_info=True)

            subprocess.run(['umount', '/var/lib/systemd/coredump'], check=False)
            os.makedirs('/var/lib/systemd/coredump', exist_ok=True)
            subprocess.run(['mount', '--bind', corepath, '/var/lib/systemd/coredump'])

        return self.middleware.call_sync('systemdataset.config')

    @private
    def query_pools_for_system_dataset(self, exclude_pool=None):
        """
        Pools with passphrase-locked root level datasets are permitted as system
        dataset targets. This is because ZFS encryption is at the dataset level
        rather than pool level, and we use a legacy mount for the system dataset.
        Key format is only exposed via libzfs and so reading mountinfo here is
        insufficient.
        """
        rv = list()
        for i in query_imported_fast_impl().values():
            if (
                exclude_pool and exclude_pool == i['name']
                or i['name'] in BOOT_POOL_NAME_VALID
            ):
                continue

            ds = self.call_sync2(
                self.s.zfs.resource.query_impl,
                ZFSResourceQuery(paths=[i['name']], properties=['encryption'])
            )
            if not ds:
                continue

            enc = get_encryption_info(ds[0]['properties'])
            if not enc.encrypted or not enc.locked or enc.encryption_type == 'passphrase':
                rv.append(i['name'])
        return rv

    @private
    async def setup_datasets(self, pool, uuid):
        """
        Make sure system datasets for `pool` exist and have the right mountpoint property. Return the datasets to
        mount. A dataset that the pwenc secret encrypts is not returned if it cannot be set up.
        """
        boot_pool = await self.middleware.call('boot.pool_name')
        root_dataset_is_passphrase_encrypted = False
        if pool != boot_pool:
            p = await self.call2(
                self.s.zfs.resource.query_impl,
                ZFSResourceQuery(paths=[pool], properties=['encryption'])
            )
            if not p:
                raise ValidationError(
                    'sysdataset_setup_datasets.pool',
                    f'Pool {pool!r} does not exist.',
                    errno.ENOENT,
                )
            else:
                enc = get_encryption_info(p[0]['properties'])
                root_dataset_is_passphrase_encrypted = enc.encryption_type == 'passphrase'

        datasets = {i['name']: i for i in get_system_dataset_spec(pool, uuid)}
        datasets_prop = {
            i['name']: i['properties']
            for i in await self.call2(
                self.s.zfs.resource.query_impl,
                ZFSResourceQuery(
                    paths=list(datasets),
                    properties=['encryption', 'quota', 'used'] + list(SystemDatasetZfsProperties)
                )
            )
        }
        failed = []
        for dataset, config in datasets.items():
            props = config['props']
            # A dataset encrypted with the pwenc secret is its own encryption root.
            pwenc_encrypted = config.get('pwenc_encrypted', False)
            # Disable encryption for system managed datasets that are
            # configured on zpools that are passphrase-encrypted.
            if root_dataset_is_passphrase_encrypted and not pwenc_encrypted:
                props['encryption'] = 'off'
            is_cores_ds = dataset.endswith('/cores')
            if is_cores_ds:
                props['quota'] = '1073741824'  # 1G, needs to be raw value for update_props_dict comparison to work

            if pwenc_encrypted:
                existing = datasets_prop.get(dataset)
                try:
                    created = await self.middleware.call(
                        'systemdataset.setup_encrypted_dataset', dataset, props,
                        None if existing is None else existing['encryption']['raw'],
                    )
                except Exception as e:
                    # The dataset is not mounted, so the services that use it do not start. Nothing goes to an
                    # unencrypted directory in its place. A CallError says what to do.
                    self.logger.error('%s: failed to set up the encrypted dataset: %s', dataset, e, exc_info=True)
                    failed.append(dataset)
                    continue

                if created:
                    continue

            if dataset not in datasets_prop:
                await self.middleware.call(
                    'pool.dataset.create_impl', CreateImplArgs(name=dataset, ztype='FILESYSTEM', zprops=props)
                )
            elif is_cores_ds and datasets_prop[dataset]['used']['value'] >= 1024 ** 3:
                try:
                    await self.call2(self.s.zfs.resource.destroy_impl, dataset, recursive=True, destroy_clones=True)
                    await self.middleware.call(
                        'pool.dataset.create_impl', CreateImplArgs(name=dataset, ztype='FILESYSTEM', zprops=props)
                    )
                except Exception:
                    self.logger.warning("Failed to replace dataset [%s].", dataset, exc_info=True)
            else:
                update_props_dict = dict()
                for k, v in props.items():
                    if datasets_prop[dataset][k]['raw'] != v:
                        # use `raw` key instead of `value` since
                        # the latter will do some fancy translation
                        # depending on the property.
                        # (i.e. if raw == "on" value == True)
                        update_props_dict[k] = v

                if update_props_dict:
                    await self.middleware.call(
                        'pool.dataset.update_impl',
                        UpdateImplArgs(name=dataset, zprops=update_props_dict)
                    )

        for dataset in failed:
            del datasets[dataset]

        return list(datasets.values())

    @private
    @pass_thread_local_storage
    def setup_encrypted_dataset(self, tls, dataset, props, encryption):
        """
        Make sure that `dataset` is encrypted with the pwenc secret and that its key is loaded. Return True if the
        dataset was made with `props`.
        """
        return setup_pwenc_dataset(tls, dataset, props, encryption)

    @private
    @pass_thread_local_storage
    def rekey_encrypted_datasets(self, tls, secret_path):
        """
        Wrap the keys of the system datasets that the pwenc secret encrypts with the secret at `secret_path`. Only the
        node that has imported the pool of the system dataset does this. The boot pool has no such dataset.
        """
        config = self.middleware.call_sync('systemdataset.config')
        imported = {pool['name'] for pool in query_imported_fast_impl().values()}
        if config['pool'] == self.middleware.call_sync('boot.pool_name') or config['pool'] not in imported:
            return

        spec = get_system_dataset_spec(config['pool'], config['uuid'])
        names = [ds['name'] for ds in spec if ds.get('pwenc_encrypted')]
        for found in self.call_sync2(
            self.s.zfs.resource.query_impl,
            ZFSResourceQuery(paths=names, properties=['encryption', 'keyformat', 'keylocation', 'keystatus']),
        ):
            # A dataset that does not exist is made with the new secret at the next boot. A locked one cannot be
            # wrapped again. It can be encrypted with the new secret already, on a pool of the system that saved the
            # configuration.
            enc = get_encryption_info(found['properties'])
            if enc.encrypted and not enc.locked:
                rekey_pwenc_dataset(tls, found['name'], secret_path)

    def __create_relevant_paths(self, ds_name, create_paths):
        for create_path_config in create_paths:
            try:
                os.makedirs(create_path_config['path'], exist_ok=True)
                cpath_stat = os.stat(create_path_config['path'])
                if all(create_path_config[k] for k in ('uid', 'gid')) and (
                    cpath_stat.st_uid != create_path_config['uid'] or cpath_stat.st_gid != create_path_config['gid']
                ):
                    os.chown(create_path_config['path'], create_path_config['uid'], create_path_config['gid'])

                if (mode := create_path_config.get('mode')) and (cpath_stat.st_mode & 0o777) != mode:
                    os.chmod(create_path_config['path'], mode)
            except Exception:
                self.logger.exception(
                    'Failed to ensure %r path for %r dataset', create_path_config['path'], ds_name,
                )

    def __mount(self, datasets, path=SYSDATASET_PATH):
        """
        Mount group of datasets associated with our system dataset.
        `datasets` are the datasets that `setup_datasets` returned.
        `path` will be either  SYSDATASET_PATH or temp dir in the middlewared
        rundir. The latter occurs when migrating dataset between pools.
        """
        mounted = False
        for ds_config in datasets:
            dataset, name = ds_config['name'], os.path.basename(ds_config['name'])

            mountpoint = ds_config.get('mountpoint', f'{SYSDATASET_PATH}/{name}').replace(SYSDATASET_PATH, path)

            if os.path.ismount(mountpoint):
                continue

            with suppress(FileExistsError):
                os.mkdir(mountpoint)
            subprocess.run(['mount', '-t', 'zfs', dataset, mountpoint], check=True)

            # A migration mounts the same datasets twice, so the spec stays as it is.
            chown_config = dict(ds_config['chown_config'])
            mode_perms = chown_config.pop('mode')
            mountpoint_stat = os.stat(mountpoint)
            if mountpoint_stat.st_uid != chown_config['uid'] or mountpoint_stat.st_gid != chown_config['gid']:
                os.chown(mountpoint, **chown_config)

            if (mountpoint_stat.st_mode & 0o777) != mode_perms:
                os.chmod(mountpoint, mode_perms)

            mounted = True
            if path == SYSDATASET_PATH:
                # Close TDB handles opened before the mount; they are reopened lazily as needed.
                close_sysdataset_tdb_handles()
                self.__create_relevant_paths(ds_config['name'], ds_config.get('create_paths', []))
                self.__post_mount_actions(ds_config['name'], ds_config.get('post_mount_actions', []))

        return mounted

    def __post_mount_actions(self, ds_name, actions):
        for action in actions:
            try:
                self.middleware.call_sync(action['method'], *action.get('args', []))
            except Exception:
                self.logger.error(
                    'Failed to run post mount action %r endpoint for %r dataset',
                    action['method'], ds_name, exc_info=True,
                )
            else:
                self.logger.info(
                    'Successfully ran post mount action %r endpoint for %r dataset', action['method'], ds_name
                )

    def __umount(self, pool, uuid, retry=True):
        """
        Umount the group of datasets associated with the system dataset.
        When migrating between system datasets, `pool` will be filesystem
        mounted in middleware rundir for one of the umount calls.

        This is why mount info is checked before manipulating sysdataset_path.
        """
        # Find mount by source
        mntinfo = None
        for mount in iter_mountinfo():
            if mount['mount_source'] == f'{pool}/.system':
                mntinfo = mount
                break

        if not mntinfo:
            # Pool's system dataset not mounted
            return

        mp = mntinfo['mountpoint']
        if retry:
            flags = '-f' if not self.middleware.call_sync('failover.licensed') else '-l'
        else:
            # We're doing a retry and have logged a warning message pointing fingers
            # at offending processes so that a dev can hopefully fix it later on.
            flags = '-lf'

        try:
            subprocess.run(['umount', flags, '--recursive', mp], check=True, capture_output=True)
        except subprocess.CalledProcessError as e:
            stderr = e.stderr.decode()
            if 'no mount point specified' in stderr:
                return
        else:
            return

        error = f'Unable to umount {mp}: {stderr}'
        if 'target is busy' in stderr:
            # error message is of format "umount: <mountpoint>: target is busy"
            ds_mp = stderr.split(':')[1].strip()
            processes = self.middleware.call_sync('pool.dataset.processes_using_paths', [ds_mp], True, True)

            if retry:
                self.logger.warning("The following processes are using %s: %s",
                                    ds_mp, json.dumps(processes, indent=2))
                return self.__umount(pool, uuid, False)

            error += f'\nThe following processes are using {ds_mp!r}: ' + json.dumps(processes, indent=2)

        raise CallError(error) from None

    @private
    def migrate(self, _from, _to):
        """
        Migrate system dataset to a new pool. If it is moving from
        an existing pool, then the new datasets are mounted in
        the middleware rundir temprorarily so that data can be
        rsynced from the old pool.
        """
        config = self.middleware.call_sync('systemdataset.config')

        os.makedirs(SYSDATASET_PATH, mode=0o755, exist_ok=True)
        datasets = self.middleware.call_sync('systemdataset.setup_datasets', _to, config['uuid'])

        if _from:
            path = f'{MIDDLEWARE_RUN_DIR}/system.new'
            if not os.path.exists(f'{MIDDLEWARE_RUN_DIR}/system.new'):
                os.mkdir(f'{MIDDLEWARE_RUN_DIR}/system.new')
            else:
                # Make sure we clean up any previous attempts
                subprocess.run(['umount', '-R', path], check=False)
        else:
            path = SYSDATASET_PATH

        self.__mount(datasets, path=path)

        # context manager handles service stop / restart
        with self.release_system_dataset():
            if _from:
                # A dataset that the pwenc secret encrypts is not copied. On the boot pool, the copy would not be
                # encrypted. TrueSearch builds its indexes again.
                exclude = [
                    f'--exclude=/{os.path.basename(ds["name"])}'
                    for ds in get_system_dataset_spec(_from, config['uuid'])
                    if ds.get('pwenc_encrypted')
                ]
                cp = subprocess.run(
                    ['rsync', '-az', *exclude, f'{SYSDATASET_PATH}/', f'{MIDDLEWARE_RUN_DIR}/system.new'],
                    check=False,
                    capture_output=True
                )
                # Exit code 24 means "some files vanished before they could be
                # transferred".  This is expected when rsyncing a live system
                # directory — lock files (e.g. nfs/.etab.lock) can disappear
                # between rsync's directory scan and the actual transfer.
                # The rsync plugin (RsyncReturnCode.nonfatals) treats 24 the
                # same way: non-fatal.
                if cp.returncode in (0, 24):
                    # Let's make sure that we don't have coredump directory mounted
                    subprocess.run(['umount', '/var/lib/systemd/coredump'], check=False)
                    self.__umount(_from, config['uuid'])
                    self.__umount(_to, config['uuid'])
                    self.__mount(datasets, SYSDATASET_PATH)
                    proc = subprocess.Popen(f'zfs list -H -o name {_from}/.system|xargs zfs destroy -r', shell=True)
                    proc.communicate()

                    os.rmdir(f'{MIDDLEWARE_RUN_DIR}/system.new')
                else:
                    raise CallError(f'Failed to rsync from {SYSDATASET_PATH}: {cp.stderr.decode()}')

    @contextmanager
    @private
    def release_system_dataset(self):
        """
        This context manager is used to toggle system-dataset dependent services and
        tasks for cases where the dataset is unmounted / remounted.

        The operations are performed under a lock because systemdataset.update() and
        systemdataset.setup() both can lead to this being called, and we don't want
        simultaneous releases of system dataset.
        """
        with self.sysdataset_release_lock:
            # TODO: Review these services because /var/log no longer sits on
            # the system dataset so any service that could potentially open
            # a file descriptor underneath /var/log will no longer need to be
            # stopped/restarted to allow the system dataset to migrate
            restart = ['netdata', 'truenas_zfstierd']
            if self.middleware.call_sync('service.started', 'nfs'):
                restart.append('nfs')
            if self.middleware.call_sync('service.started', 'open-vm-tools'):
                restart.append('open-vm-tools')
            # Both TrueSearch daemons map the index files on the system dataset, and one daemon alone still holds them.
            # After a swap, the post-mount action of the index dataset, `truesearch.post_dataset_mount_action`, starts
            # them again. After a failure, `truesearch.configure` runs here.
            truesearch = self.call_sync2(self.s.truesearch.alive)
            finished = False

            try:
                for i in restart:
                    self.middleware.call_sync('service.control', 'STOP', i).wait_sync(raise_error=True)
                if truesearch:
                    self.middleware.call_sync('service.control', 'STOP', 'truesearch').wait_sync(raise_error=True)

                close_sysdataset_tdb_handles()
                yield
                finished = True
            finally:
                restart.reverse()
                for i in restart:
                    self.middleware.call_sync('service.control', 'START', i).wait_sync(raise_error=True)
                if truesearch and not finished:
                    self.call_sync2(self.s.truesearch.configure)

    @private
    def get_system_dataset_spec(self, pool, uid):
        return get_system_dataset_spec(pool, uid)


async def pool_post_create(middleware, pool):
    if (await middleware.call('systemdataset.config'))['pool'] == await middleware.call('boot.pool_name'):
        await middleware.call('systemdataset.setup')


async def pool_post_import(middleware, pool):
    """
    On pool import we may need to reconfigure system dataset.
    """
    await middleware.call('systemdataset.setup')


async def pool_pre_export(middleware, pool, options, job):
    sysds = await middleware.call('systemdataset.config')
    if sysds['pool'] == pool:
        job.set_progress(40, 'Reconfiguring system dataset')
        sysds_job = await middleware.call('systemdataset.update', {
            'pool': None, 'pool_exclude': pool,
        })
        await sysds_job.wait()
        if sysds_job.error:
            raise CallError(f'This pool contains system dataset, but its reconfiguration failed: {sysds_job.error}')


def on_config_upload(middleware, path):
    # The pwenc secret of an uploaded configuration replaces the secret of this system at the next boot. The index
    # dataset must then unlock with the new secret.
    if os.path.exists(PWENC_UPLOADED) and not filecmp.cmp(PWENC_UPLOADED, PWENC_FILE_SECRET, shallow=False):
        middleware.call_sync('systemdataset.rekey_encrypted_datasets', PWENC_UPLOADED)


async def setup(middleware):
    def setup_paths():
        os.makedirs(SYSDATASET_PATH, mode=0o755, exist_ok=True)
        if not os.path.exists('/var/cache/nscd') or not os.path.islink('/var/cache/nscd'):
            if os.path.exists('/var/cache/nscd'):
                shutil.rmtree('/var/cache/nscd')

            os.makedirs('/var/run/nscd/cache', exist_ok=True)

        if not os.path.islink('/var/cache/nscd'):
            os.symlink('/var/run/nscd/cache', '/var/cache/nscd')

    middleware.register_hook('pool.post_create', pool_post_create)
    # Reconfigure system dataset first thing after we import a pool.
    middleware.register_hook('pool.post_import', pool_post_import, order=-10000)
    middleware.register_hook('pool.pre_export', pool_pre_export, order=40, raise_error=True)
    middleware.register_hook('config.on_upload', on_config_upload, sync=True)

    try:
        await middleware.run_in_thread(setup_paths)
    except Exception:
        middleware.logger.error('Error moving cache away from boot pool', exc_info=True)
