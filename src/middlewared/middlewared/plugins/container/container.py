import asyncio
import errno
import itertools
import os
import re
import shlex
import uuid

from truenas_pylibvirt import DomainDoesNotExistError
from truenas_pylibvirt.domain.base.configuration import parse_numeric_set
from truenas_pylicensed.features import LicenseFeature

from middlewared.api import api_method
from middlewared.api.base import BaseModel, Excluded, excluded_field
from middlewared.api.current import (
    ContainerEntry,
    ContainerCreateArgs, ContainerCreateResult,
    ContainerUpdateArgs, ContainerUpdateResult,
    ContainerDeleteArgs, ContainerDeleteResult,
    ContainerPoolChoicesArgs, ContainerPoolChoicesResult,
    ZFSResourceQuery,
    ZFSResourceSnapshotCloneQuery,
    ZFSResourceSnapshotCountQuery,
    ZFSResourceSnapshotDestroyQuery,
)
from middlewared.job import JobCancelledException, State
from middlewared.plugins.zfs.exceptions import ZFSDestroyFailedException
from middlewared.plugins.zfs.utils import get_encryption_info
from middlewared.pylibvirt import gather_pylibvirt_domains_states, get_pylibvirt_domain_state
from middlewared.service import CallError, CRUDService, job, private, ValidationError, ValidationErrors
import middlewared.sqlalchemy as sa
from middlewared.utils import BOOT_POOL_NAME_VALID
from middlewared.utils.cpu import online_cpus
from middlewared.utils.libvirt.utils import same_uuid
from middlewared.utils.memory import get_memory_info
from middlewared.utils.zfs import query_imported_fast_impl

from .nsenter import CAPABILITIES
from .utils import container_dataset

# Based on RFC 1123 hostname rules but with a tighter total-length cap of 100
# characters (RFC 1123 allows 253).  Container names become part of ZFS dataset
# paths (e.g. pool/.truenas_containers/containers/<name>) and ZFS has a practical
# limit of ZFS_MAX_DATASET_NAME_LEN.  Capping at 100 leaves
# comfortable headroom for the dataset path prefix and snapshot names.
RE_NAME = re.compile(
    r"\A"
    # glibc resolves a name of only numeric labels (decimal, octal, 0x hex) as an IPv4
    # literal and skips /etc/hosts, e.g. "123" -> 0.0.0.123, "0x7f.1" -> 127.0.0.1.
    r"(?!(?:(?:\d+|0x[0-9a-f]*)\.)*(?:\d+|0x[0-9a-f]*)\Z)"
    r"(?=.{1,100}\Z)"                                    # total length 1-100 (see above)
    r"(?:[a-z0-9](?:[a-z0-9\-]{0,61}[a-z0-9])?\.)*"     # zero or more non-final labels
    r"[a-z0-9](?:[a-z0-9\-]{0,61}[a-z0-9])?"            # final label (1-63 chars)
    r"\Z",
    re.IGNORECASE,
)


def cpuset_error(cpuset: str, online: frozenset[int]) -> str | None:
    if '_' in cpuset:
        return 'Underscores are not allowed in CPU set values'
    if any(c.isspace() for c in cpuset):
        return 'Whitespace is not allowed in CPU set values'
    try:
        cpus = parse_numeric_set(cpuset)
    except ValueError as e:
        return f'Invalid cpuset format: {e}'
    if offline := set(cpus) - online:
        return f'CPU(s) {", ".join(map(str, sorted(offline)))} are not online'
    return None


class ContainerModel(sa.Model):
    __tablename__ = 'container_container'

    id = sa.Column(sa.Integer(), primary_key=True)
    uuid = sa.Column(sa.Text())
    name = sa.Column(sa.Text())
    description = sa.Column(sa.Text())
    autostart = sa.Column(sa.Boolean())
    time = sa.Column(sa.Text())
    cpuset = sa.Column(sa.Text(), nullable=True)
    memory = sa.Column(sa.Integer(), nullable=True)
    shutdown_timeout = sa.Column(sa.Integer())
    dataset = sa.Column(sa.Text())
    init = sa.Column(sa.Text())
    initdir = sa.Column(sa.Text(), nullable=True)
    initenv = sa.Column(sa.JSON(dict))
    inituser = sa.Column(sa.Text(), nullable=True)
    initgroup = sa.Column(sa.Text(), nullable=True)
    idmap_slice = sa.Column(sa.Integer(), nullable=True)
    capabilities_policy = sa.Column(sa.Text())
    capabilities_state = sa.Column(sa.JSON(dict))


class ContainerCreateWithDataset(ContainerCreateArgs.model_fields['container_create'].annotation):
    pool: Excluded = excluded_field()
    image: Excluded = excluded_field()
    dataset: str


class ContainerCreateWithDatasetArgs(BaseModel):
    container_create: ContainerCreateWithDataset


class ContainerCreateWithDatasetResult(ContainerCreateResult):
    pass


class ContainerService(CRUDService):

    class Config:
        namespace = 'container'
        datastore = 'container.container'
        datastore_extend = 'container.extend'
        datastore_extend_context = 'container.extend_context'
        cli_namespace = 'service.container'
        role_prefix = 'CONTAINER'
        entry = ContainerEntry

    @private
    def extend_context(self, rows, extra):
        return {
            'states': gather_pylibvirt_domains_states(
                self.middleware,
                rows,
                self.middleware.libvirt_domains_manager.containers_connection,
                lambda container: self.middleware.call_sync(
                    'container.pylibvirt_container', self.extend_container(container),
                ),
            ),
        }

    @private
    async def extend(self, container, context):
        devices = await self.middleware.call(
            'container.device.query',
            [('container', '=', container['id'])],
            {'force_sql_filters': True},
        )

        container.update({
            'status': get_pylibvirt_domain_state(context['states'], container),
            'devices': devices,
        })

        self.extend_container(container)

        return container

    @private
    def extend_container(self, container):
        idmap_slice = container.pop('idmap_slice')
        if idmap_slice is None:
            container['idmap'] = None
        elif idmap_slice == 0:
            container['idmap'] = {'type': 'DEFAULT'}
        else:
            container['idmap'] = {
                'type': 'ISOLATED',
                'slice': idmap_slice,
            }

        return container

    @private
    def compress(self, container):
        idmap = container.pop('idmap')
        if idmap is None:
            container['idmap_slice'] = None
        elif idmap['type'] == 'DEFAULT':
            container['idmap_slice'] = 0
        elif idmap['type'] == 'ISOLATED':
            container['idmap_slice'] = idmap['slice']

    @private
    async def validate_pool(self, verrors, schema, pool):
        if pool not in await self.middleware.call("container.pool_choices"):
            verrors.add(
                schema,
                'Pool not found.'
            )

    @private
    async def validate(self, verrors, schema_name, data, old=None):
        if not await self.license_active():
            verrors.add(
                f'{schema_name}.name',
                'System is not licensed to use containers.'
            )

        if data['uuid'] is None:
            data['uuid'] = str(uuid.uuid4())

        if old is None or data['uuid'] != old['uuid']:
            rows = await self.middleware.call('datastore.query', 'container.container', [])
            if any(
                (old is None or row['id'] != old['id']) and row['uuid'] and same_uuid(data['uuid'], row['uuid'])
                for row in rows
            ):
                verrors.add(f'{schema_name}.uuid', 'A container with this UUID already exists.', errno.EEXIST)

        if data['idmap'] is not None:
            if data['idmap']['type'] == 'ISOLATED':
                if data['idmap']['slice'] is None:
                    used_slices = {
                        container['idmap']['slice']
                        for container in await self.middleware.call('container.query')
                        if container['idmap'] is not None and container['idmap']['type'] == 'ISOLATED'
                    }
                    for idmap_slice in itertools.count(1):
                        if idmap_slice not in used_slices:
                            break

                    data['idmap']['slice'] = idmap_slice

        if invalid_caps := set(data['capabilities_state']) - CAPABILITIES:
            verrors.add(
                f'{schema_name}.capabilities_state',
                f'Invalid capabilities: {", ".join(sorted(invalid_caps))}'
            )

        try:
            init = shlex.split(data['init'])
        except ValueError as e:
            verrors.add(f'{schema_name}.init', f'Parse error: {e.args[0]}')
        else:
            if not init:
                verrors.add(f'{schema_name}.init', 'Must not be empty')

        # Only rechecked on change, so a host that has since lost CPUs or memory does not block unrelated edits.
        if data['cpuset'] and (old is None or data['cpuset'] != old['cpuset']):
            if error := cpuset_error(data['cpuset'], await self.middleware.run_in_thread(online_cpus)):
                verrors.add(f'{schema_name}.cpuset', error)

        if data['memory'] is not None and (old is None or data['memory'] != old['memory']):
            host_memory = (await self.middleware.run_in_thread(get_memory_info))['total'] // 1024 ** 2
            if data['memory'] > host_memory:
                verrors.add(f'{schema_name}.memory', f"Cannot exceed the host's physical memory ({host_memory} MiB)")

        filters = [('name', '=', data['name'])]
        if old:
            filters.append(('id', '!=', old['id']))

        if await self.middleware.call('container.query', filters):
            verrors.add(
                f'{schema_name}.name',
                'A container with this name already exists.', errno.EEXIST
            )
        elif (old is None or old['name'] != data['name']) and not RE_NAME.match(data['name']):
            verrors.add(
                f'{schema_name}.name',
                'Name must be a valid hostname (up to 100 characters total): 1-63 characters per label, '
                'only letters, digits, and hyphens within each label, labels separated by dots, '
                'and must not consist only of numeric labels.'
            )

    @api_method(
        ContainerCreateArgs,
        ContainerCreateResult,
        audit='Container create',
        audit_extended=lambda data: data['name'],
    )
    @job(lock=lambda args: f'container_create:{args[0].get("name")}', abortable=True)
    async def do_create(self, job, data):
        """
        Create a Container.
        """
        # Use preferred pool from config if pool not specified
        pool = data.pop('pool') or (await self.middleware.call('lxc.config'))['preferred_pool']
        verrors = ValidationErrors()
        await self.validate(verrors, 'container_create', data)
        if not pool:
            verrors.add(
                'container_create.pool',
                'Either configure a preferred pool in lxc settings or provide a pool name.'
            )
        else:
            await self.validate_pool(verrors, 'container_create.pool', pool)

        verrors.check()

        image = data.pop('image')
        pull_job = await self.middleware.call('container.image.pull', pool, image)
        try:
            image_snapshot = await job.wrap(pull_job)
        except asyncio.CancelledError:
            pull_job.abort()
            raise
        except ValidationErrors as image_verrors:
            verrors.add_child('container_create.image', image_verrors)
            verrors.check()

        if pull_job.state == State.ABORTED:
            raise JobCancelledException()

        await self.middleware.call('container.ensure_datasets', pool)
        data['dataset'] = os.path.join(container_dataset(pool), f'containers/{data["name"]}')

        # Populate dataset
        if pool == image_snapshot.split('@')[0].split('/')[0]:  # noqa
            # The container is in the same pool as images. We can just clone the image.
            # Both the image snapshot and the destination live under
            # .truenas_containers, which is an internal (delete-guarded) path, and
            # pool.snapshot.clone has no bypass passthrough - so clone directly.
            await self.call2(
                self.s.zfs.resource.snapshot.clone_impl,
                ZFSResourceSnapshotCloneQuery(
                    snapshot=image_snapshot,  # noqa
                    dataset=data['dataset'],
                    bypass=True,
                ),
            )
            await self.call2(self.s.zfs.resource.mount, data['dataset'])
        else:
            # The container is on the different pool. Let's replicate the image.
            source_dataset, source_snapshot = image_snapshot.split('@', 1)  # noqa
            await job.wrap(await self.middleware.call(
                'replication.run_onetime', {
                    'direction': 'PUSH',
                    'transport': 'LOCAL',
                    'source_datasets': [source_dataset],
                    'target_dataset': data['dataset'],
                    'recursive': True,
                    'name_regex': source_snapshot,
                    'retention_policy': 'SOURCE',
                    'replicate': True,
                    'readonly': 'IGNORE',
                }
            ))
            await self.call2(
                self.s.zfs.resource.snapshot.destroy_impl,
                ZFSResourceSnapshotDestroyQuery(path=f'{data["dataset"]}@{source_snapshot}', bypass=True),
            )

        return await self.create_with_dataset(data)

    @api_method(ContainerCreateWithDatasetArgs, ContainerCreateWithDatasetResult, private=True)
    async def create_with_dataset(self, data):
        verrors = ValidationErrors()
        await self.validate(verrors, 'container_create', data)
        verrors.check()

        self.compress(data)
        container_id = await self.middleware.call('datastore.insert', 'container.container', data)
        await self.middleware.call('etc.generate', 'libvirt_guests')

        return await self.get_instance(container_id)

    @api_method(
        ContainerUpdateArgs,
        ContainerUpdateResult,
        audit='Container update',
        audit_callback=True,
    )
    async def do_update(self, audit_callback, id_, data):
        """
        Update a Container.
        """
        old = await self.get_instance(id_)
        del old['devices']
        new = old.copy()
        new.update(data)
        audit_callback(new['name'])

        verrors = ValidationErrors()
        await self.validate(verrors, 'container_update', new, old=old)
        verrors.check()

        name_changed = old['name'] != new['name']
        if name_changed:
            if old['status']['state'] != 'STOPPED':
                raise CallError('Container must be stopped before renaming.')

            old_dataset = old['dataset']
            new_dataset = old_dataset[:old_dataset.rfind('/') + 1] + new['name']
            await self.call2(self.s.zfs.resource.rename, old_dataset, new_dataset)
            new['dataset'] = new_dataset

        for key in ('status', ):
            new.pop(key, None)

        self.compress(new)
        await self.middleware.call('datastore.update', 'container.container', id_, new)

        if old['shutdown_timeout'] != new['shutdown_timeout']:
            await self.middleware.call('etc.generate', 'libvirt_guests')

        return await self.get_instance(id_)

    @api_method(
        ContainerDeleteArgs,
        ContainerDeleteResult,
        audit='Container delete',
        audit_callback=True,
    )
    @job(lock=lambda args: f'container_delete:{args[0]}')
    def do_delete(self, job, audit_callback, id_, options):
        """
        Delete a Container.

        A container whose dataset has child datasets or snapshots is refused unless ``recursive`` is
        set, which destroys them along with any clones of those snapshots - data that cannot be
        recovered afterwards.
        """
        container = self.middleware.call_sync("container.get_instance", id_)
        audit_callback(container['name'])

        if container['status']['state'] != 'STOPPED' and not options['force']:
            raise ValidationError(
                'container_delete.force',
                f'Container {container["name"]!r} is {container["status"]["state"].lower()}. Stop it first, '
                f'or pass force=True to stop and delete it.',
                errno.EBUSY,
            )

        # A dataset that is already missing - a victim of a legacy .ix-virt deletion,
        # say - is not an error; the dangling records are still cleaned up below.
        resources = self.call_sync2(
            self.s.zfs.resource.query_impl,
            ZFSResourceQuery(paths=[container['dataset']], properties=None, get_children=True),
        )
        dataset_exists = bool(resources)

        # Everything a non-recursive destroy would refuse has to be caught before libvirt is
        # touched. Undefining the domain is not itself destructive - the next start rebuilds it
        # from the container's configuration - but getting there kills a running container and
        # discards a suspended one's state, and the destroy then fails anyway.
        if dataset_exists and not options['recursive']:
            if len(resources) > 1:
                raise ValidationError(
                    'container_delete.recursive',
                    f'Container {container["name"]!r} dataset {container["dataset"]!r} has child datasets. '
                    'Set `recursive` to delete the container together with them.',
                    errno.ENOTEMPTY,
                )

            snapshots = self.call_sync2(
                self.s.zfs.resource.snapshot.count_impl,
                ZFSResourceSnapshotCountQuery(paths=[container['dataset']]),
            ).get(container['dataset'], 0)
            if snapshots:
                raise ValidationError(
                    'container_delete.recursive',
                    f'Container {container["name"]!r} dataset {container["dataset"]!r} has {snapshots} snapshot(s). '
                    'Set `recursive` to delete the container together with them.',
                    errno.ENOTEMPTY,
                )

        self.delete_container_from_libvirt(container)

        # Destroy the dataset first and only remove the DB records once it is
        # actually gone, so a failed destroy never orphans the dataset with no
        # container row pointing at it.
        if dataset_exists:
            # bypass, because the container plugin owns everything under its own dataset and
            # must keep being able to destroy it if that tree is ever marked a protected path.
            try:
                self.call_sync2(
                    self.s.zfs.resource.destroy_impl, container['dataset'], recursive=options['recursive'],
                    destroy_clones=options['recursive'], bypass=True,
                )
            except ZFSDestroyFailedException as e:
                raise CallError(f'Failed to delete container {container["name"]!r} dataset: {e.message}')

        self.delete_container_from_db(container)
        self.middleware.call_sync('etc.generate', 'libvirt_guests')

    @private
    def delete_container_from_libvirt(self, container):
        pylibvirt_container = self.middleware.call_sync("container.pylibvirt_container", container)
        try:
            self.middleware.libvirt_domains_manager.containers.delete(pylibvirt_container)
        except DomainDoesNotExistError:
            pass

    @private
    def delete_container_from_db(self, container):
        for device in container['devices']:
            self.middleware.call_sync('datastore.delete', 'container.device', device['id'])

        self.middleware.call_sync('datastore.delete', 'container.container', container['id'])

    @api_method(ContainerPoolChoicesArgs, ContainerPoolChoicesResult, roles=['CONTAINER_READ'])
    async def pool_choices(self):
        """
        Pool choices for container creation.
        """
        pools = {}
        imported_pools = await self.middleware.run_in_thread(query_imported_fast_impl)
        for ds in await self.call2(
            self.s.zfs.resource.query_impl,
            ZFSResourceQuery(
                paths=[
                    p['name']
                    for p in imported_pools.values()
                    if p['name'] not in BOOT_POOL_NAME_VALID
                ],
                properties=['encryption'],
            )
        ):
            enc = get_encryption_info(ds['properties'])
            if not enc.locked:
                pools[ds['name']] = ds['name']

        return pools

    @private
    async def license_active(self):
        """
        Returns whether this system is entitled to run containers.
        """
        return (await self.call2(self.s.truenas.entitlements.check, LicenseFeature.CONTAINERS)).entitled
