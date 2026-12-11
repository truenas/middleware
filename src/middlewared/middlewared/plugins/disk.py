import asyncio
from concurrent.futures import ThreadPoolExecutor

from truenas_pylicensed.features import LicenseFeature

from middlewared.api import Event, api_method
from middlewared.api.current import (
    DiskEntry,
    DiskQueryAddedEvent,
    DiskQueryChangedEvent,
    DiskQueryRemovedEvent,
    DiskUpdateArgs,
    DiskUpdateResult,
    ZpoolListOptions,
)
from middlewared.service import CRUDService, ValidationError, filterable_api_method, private
import middlewared.sqlalchemy as sa
from middlewared.utils.disks_.disk_class import DiskEntry as DiskEntryObj
from middlewared.utils.hardware import get_hardware_class


def sed_statuses(names):
    # pylibsed drops the GIL for each drive round trip, so the disks are probed in parallel.
    # An Enterprise SSC probe is several TCG sessions and takes about 0.34 s a disk.
    with ThreadPoolExecutor(max_workers=64) as executor:
        return dict(zip(names, executor.map(
            lambda name: DiskEntryObj(name=name, devpath=f'/dev/{name}').sed_status(), names,
        )))


class DiskModel(sa.Model):
    __tablename__ = 'storage_disk'

    disk_identifier = sa.Column(sa.String(42), primary_key=True)
    disk_name = sa.Column(sa.String(120))
    disk_subsystem = sa.Column(sa.String(10), default='')
    disk_number = sa.Column(sa.Integer(), default=1)
    disk_serial = sa.Column(sa.String(30))
    disk_lunid = sa.Column(sa.String(30), nullable=True)
    disk_size = sa.Column(sa.String(20))
    disk_description = sa.Column(sa.String(120))
    disk_transfermode = sa.Column(sa.String(120), default="Auto")
    disk_hddstandby = sa.Column(sa.String(120), default="Always On")
    disk_advpowermgmt = sa.Column(sa.String(120), default="Disabled")
    disk_expiretime = sa.Column(sa.DateTime(), nullable=True)
    disk_enclosure_slot = sa.Column(sa.Integer(), nullable=True)
    disk_passwd = sa.Column(sa.EncryptedText(), default='')
    disk_model = sa.Column(sa.String(200), nullable=True, default=None)
    disk_rotationrate = sa.Column(sa.Integer(), nullable=True, default=None)
    disk_type = sa.Column(sa.String(20), default='UNKNOWN')
    disk_kmip_uid = sa.Column(sa.String(255), nullable=True, default=None)
    disk_zfs_guid = sa.Column(sa.String(20), nullable=True)
    disk_bus = sa.Column(sa.String(20))
    disk_sed = sa.Column(sa.Boolean(), default=None, nullable=True)


class DiskService(CRUDService):

    class Config:
        datastore = 'storage.disk'
        datastore_prefix = 'disk_'
        datastore_extend = 'disk.disk_extend'
        datastore_extend_context = 'disk.disk_extend_context'
        datastore_primary_key = 'identifier'
        datastore_primary_key_type = 'string'
        event_register = False
        event_send = False
        cli_namespace = 'storage.disk'
        role_prefix = 'DISK'
        entry = DiskEntry
        events = [
            Event(
                name='disk.query',
                description='Sent on disk changes.',
                roles=['READONLY_ADMIN'],
                models={
                    'ADDED': DiskQueryAddedEvent,
                    'CHANGED': DiskQueryChangedEvent,
                    'REMOVED': DiskQueryRemovedEvent,
                }
            )
        ]

    @filterable_api_method(item=DiskEntry)
    async def query(self, filters, options):
        """
        Query disks.

        The following ``query-options.extra`` options are supported:

        ``include_expired`` *(bool)*:
            Also include expired disks (``false`` by default).

        ``passwords`` *(bool)*:
            Don't hide the KMIP password for the disks (``false`` by default).

        ``pools`` *(bool)*:
            Join the pool name for each disk (``false`` by default).
        """
        filters = filters or []
        options = options or {}
        if not options.get('extra', {}).get('include_expired', False):
            filters += [('expiretime', '=', None)]

        return await super().query(filters, options)

    @private
    async def disk_extend(self, disk, context):
        disk.pop('enabled', None)
        for key in ['advpowermgmt', 'hddstandby']:
            disk[key] = disk[key].upper()
        try:
            disk['size'] = int(disk['size'])
        except ValueError:
            disk['size'] = None

        disk['devname'] = disk['name']
        self._expand_enclosure(disk)
        if context['passwords']:
            if not disk['passwd']:
                disk['passwd'] = context['disks_keys'].get(disk['identifier'], '')
        else:
            disk.pop('passwd')
            disk.pop('kmip_uid')

        if disk['name'] in context['boot_pool_disks']:
            disk['pool'] = context['boot_pool_name']
        else:
            disk['pool'] = context['zfs_guid_to_pool'].get(disk['zfs_guid'])

        if context['real_names']:
            disk['real_name'] = context['identifier_to_name'].get(disk['identifier'])

        if disk['sed'] and (
            disk['name'] in context['boot_pool_disks'] or disk.get('real_name') in context['boot_pool_disks']
        ):
            # A PSID reset would erase the boot device and SED setup would leave it locked at the next power cycle
            disk['sed'] = False

        if context['sed_status']:
            if disk['sed']:
                disk['sed_status'], disk['sed_min_password_length'] = context['sed_statuses'][disk['name']]
            else:
                disk['sed_status'] = disk['sed_min_password_length'] = None

        return disk

    @private
    async def disk_extend_context(self, rows, extra):
        context = {
            'passwords': extra.get('passwords', False),
            'disks_keys': {},
            'real_names': extra.get('real_names', False),
            'identifier_to_name': {},

            'pools': extra.get('pools', False),
            'boot_pool_disks': [],
            'boot_pool_name': None,
            'zfs_guid_to_pool': {},
            'sed_status': extra.get('sed_status', False),
            'sed_statuses': {},
        }

        if context['passwords']:
            context['disks_keys'] = await self.middleware.call('kmip.retrieve_sed_disks_keys')

        if context['real_names']:
            context['identifier_to_name'] = {
                disk.identifier: disk.name
                for disk in await self.middleware.call('disk.get_disks')
            }

        if context['pools'] or any(row['sed'] for row in rows):
            context['boot_pool_disks'] = await self.call2(self.s.boot.get_disks)

        if context['pools']:
            context['boot_pool_name'] = await self.call2(self.s.boot.pool_name)

            for pool in await self.call2(self.s.zpool.list_impl, ZpoolListOptions(topology=True)):
                topology = await self.middleware.call('pool.transform_topology_lightweight', pool['topology'])
                for vdev in await self.middleware.call('pool.flatten_topology', topology):
                    if vdev['type'] == 'DISK':
                        context['zfs_guid_to_pool'][vdev['guid']] = pool['name']

        if context['sed_status']:
            boot = context['boot_pool_disks']
            names = [
                row['name'] for row in rows
                if row['sed'] and row['name'] not in boot
                and context['identifier_to_name'].get(row['identifier']) not in boot
            ]
            if names:
                context['sed_statuses'] = await asyncio.to_thread(sed_statuses, names)

        return context

    def _expand_enclosure(self, disk):
        if disk['enclosure_slot'] is not None:
            disk['enclosure'] = {
                'number': disk['enclosure_slot'] // 1000,
                'slot': disk['enclosure_slot'] % 1000
            }
        else:
            disk['enclosure'] = None
        del disk['enclosure_slot']

    def _compress_enclosure(self, disk):
        if disk['enclosure'] is not None:
            disk['enclosure_slot'] = disk['enclosure']['number'] * 1000 + disk['enclosure']['slot']
        else:
            disk['enclosure_slot'] = None
        del disk['enclosure']

    @api_method(DiskUpdateArgs, DiskUpdateResult)
    async def do_update(self, id_, data):
        """
        Update disk of ``id``.
        """

        old = await self.middleware.call(
            'datastore.query', 'storage.disk', [['identifier', '=', id_]], {
                'get': True, 'prefix': self._config.datastore_prefix
            }
        )
        old.pop('enabled', None)
        self._expand_enclosure(old)
        new = old.copy()
        new.update(data)

        if new['passwd'] and old['passwd'] != new['passwd']:
            entitlement = await self.call2(self.s.truenas.entitlements.check, LicenseFeature.SED)
            if not entitlement.entitled:
                raise ValidationError('disk_update.passwd', entitlement.message)

            entry = DiskEntryObj(name=new['name'], devpath=f'/dev/{new["name"]}')
            if new['sed'] and (await asyncio.to_thread(entry.sed_status))[0] == 'UNINITIALIZED':
                if error := await asyncio.to_thread(entry.sed_password_error, new['passwd'], False):
                    raise ValidationError('disk_update.passwd', error)

        if not new['passwd'] and old['passwd'] != new['passwd']:
            # We want to make sure kmip uid is None in this case
            if new['kmip_uid']:
                self.middleware.create_task(self.middleware.call('kmip.reset_sed_disk_password', id_, new['kmip_uid']))
            new['kmip_uid'] = None

        for key in ['advpowermgmt', 'hddstandby']:
            new[key] = new[key].title()

        self._compress_enclosure(new)

        await self.middleware.call(
            'datastore.update',
            self._config.datastore,
            id_,
            new,
            {'prefix': self._config.datastore_prefix}
        )

        if any(new[key] != old[key] for key in ['hddstandby', 'advpowermgmt']):
            await self.middleware.call('disk.power_management', new['name'])

        if new['passwd'] and old['passwd'] != new['passwd']:
            await self.middleware.call('kmip.sync_sed_keys', [id_])

        return await self.query([['identifier', '=', id_]], {'get': True})

    @private
    async def copy_settings(self, old, new, copy_settings, copy_description):
        keys = []
        if copy_settings:
            keys += [
                'advpowermgmt', 'hddstandby',
            ]
        if copy_description:
            keys += ['description']

        await self.middleware.call('disk.update', new['identifier'], {k: v for k, v in old.items() if k in keys})

    @private
    async def check_clean(self, disk):
        return not bool(await self.middleware.call('disk.list_partitions', disk))

    @private
    def configure_power_management(self):
        """
        This runs on boot to properly configure all power management options
        (Advanced Power Management and IDLE) for all disks.
        """
        if not get_hardware_class().is_appliance:
            for disk in self.middleware.call_sync('disk.query'):
                self.middleware.call_sync('disk.power_management', disk['name'], disk)

    @private
    async def power_management(self, dev, disk=None):
        """
        Actually sets power management for `dev`.
        `disk` is the disk.query entry and optional so this can be called only with disk name.
        """

        if not disk:
            disk = await self.middleware.call('disk.query', [('name', '=', dev)])
            if not disk:
                return
            disk = disk[0]

        return await self.middleware.call('disk.power_management_impl', dev, disk)


async def _event_system_ready(middleware, event_type, args):
    middleware.create_task(middleware.call('disk.configure_power_management'))


def setup(middleware):
    # Run disk tasks once system is ready (e.g. power management)
    middleware.event_subscribe('system.ready', _event_system_ready)
