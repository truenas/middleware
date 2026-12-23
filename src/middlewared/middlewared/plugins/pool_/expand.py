import logging
import os

from middlewared.api import api_method
from middlewared.api.base import BaseModel
from middlewared.api.current import DiskPartitionEntry, PoolExpandArgs, PoolExpandResult
from middlewared.service import Service, job
from middlewared.utils.disks import grow_disk_partition

logger = logging.getLogger(__name__)


class PoolExpandPartitionArgs(BaseModel):
    part_data: DiskPartitionEntry


class PoolExpandPartitionResult(BaseModel):
    result: None


class PoolService(Service):

    @api_method(PoolExpandArgs, PoolExpandResult, roles=['POOL_WRITE'])
    @job(lock='pool_expand')
    async def expand(self, job, id_):
        """
        Expand pool to fit all available disk space.
        """
        pool = await self.middleware.call('pool.get_instance', id_)
        all_partitions = {p.name: p for p in await self.call2(self.s.disk.list_all_partitions)}
        vdevs = []
        for vdev in sum(pool['topology'].values(), []):
            if vdev['status'] != 'ONLINE':
                logger.debug('Not expanding vdev(%r) that is %r', vdev['guid'], vdev['status'])
                continue

            c_vdevs = []
            disks = vdev['children'] if vdev['type'] != 'DISK' else [vdev]
            skip_vdev = None
            for child in disks:
                if child['status'] != 'ONLINE':
                    skip_vdev = f'Device "{child["device"]}" status is not ONLINE ' \
                                f'(Reported status is {child["status"]})'
                    break

                part_data = all_partitions.get(child['device'])
                if not part_data:
                    skip_vdev = f'Unable to find partition data for {child["device"]}'
                elif not part_data.partition_number:
                    skip_vdev = f'Could not parse partition number from {child["device"]}'
                elif part_data.disk != child['disk']:
                    skip_vdev = f'Retrieved partition data for device {child["device"]} ' \
                                f'({part_data.disk}) does not match with disk ' \
                                f'reported by ZFS ({child["disk"]})'
                if skip_vdev:
                    break
                else:
                    c_vdevs.append((child['guid'], part_data))

            if skip_vdev:
                logger.debug('Not expanding vdev(%r): %r', vdev['guid'], skip_vdev)
                continue

            for guid, part_data in c_vdevs:
                await self.expand_partition(part_data)
                vdevs.append(guid)

        # spare/cache devices cannot be expanded
        # We resize them anyway, for cache devices, whenever we are going to import the pool
        # next, it will register the new capacity. For spares, whenever that spare is going to
        # be used, it will register the new capacity as desired.
        for topology_type in filter(
            lambda t: t not in ('spare', 'cache') and pool['topology'][t], pool['topology']
        ):
            for vdev in pool['topology'][topology_type]:
                for c_vd in filter(
                    lambda v: v['guid'] in vdevs, vdev['children'] if vdev['type'] != 'DISK' else [vdev]
                ):
                    await self.middleware.call('zfs.pool.online', pool['name'], c_vd['guid'], True)

    @api_method(PoolExpandPartitionArgs, PoolExpandPartitionResult, private=True, check_annotations=True)
    async def expand_partition(self, part_data: DiskPartitionEntry) -> None:
        size = await self.call2(self.s.disk.get_data_partition_size, part_data.disk, part_data.start)
        if size <= part_data.size:
            return

        # Wipe potential conflicting ZFS label
        wipe_size = 1024 ** 2
        wipe_start = part_data.start + size - wipe_size
        if wipe_start < part_data.end:
            return

        def wipe_label():
            with open(os.path.join('/dev', part_data.disk), 'r+b') as f:
                f.seek(wipe_start)
                f.write(b'0' * wipe_size)

        await self.middleware.run_in_thread(wipe_label)

        await self.middleware.run_in_thread(
            grow_disk_partition, part_data.disk, part_data.partition_number, size
        )
        # The kernel sends no uevent when a partition is resized, so udev keeps the old size until it probes again
        await self.call2(self.s.device.trigger_udev_events, part_data.path)
        await self.call2(self.s.device.settle_udev_events)
