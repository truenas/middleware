import pathlib

from truenas_pydisk.block import open_disk, read_geometry, reread_partitions, wipe_partitions, wipe_quick
from truenas_pydisk.gpt import data_disk_table, data_partition_size, write_gpt

from middlewared.service import CallError, Service, private


class DiskService(Service):

    @private
    def get_data_partition_size(self, disk, partition_start=0):
        size = self.middleware.call_sync('disk.get_dev_size', disk)
        # Reserve 2 GiB or disk space (but no more than 1%) to allow this disk to be replaced with a slightly
        # smaller one in the future.
        size = size - int(min(2 * 1024 ** 3, size * 0.01))
        # Subtract any preceding partition sizes
        size -= partition_start
        # Align the partition size to the even number of MiB
        align = 1024 ** 2
        size = size // align * align
        return size

    @private
    def format(self, disk, size=None):
        """Format a data drive"""
        sysfs = pathlib.Path(f'/sys/class/block/{disk}')
        if not sysfs.exists():
            raise CallError(f'Unable to retrieve disk details for {disk!r}')

        is_dif = next(sysfs.glob('device/scsi_disk/*/protection_type'), None)
        if is_dif is not None and is_dif.read_text().strip() != '0':
            # 0 == disabled, > 0 enabled
            raise CallError(f'Disk: {disk!r} is incorrectly formatted with Data Integrity Feature (DIF).')

        try:
            with open_disk(f'/dev/{disk}') as fd:
                geometry = read_geometry(fd)
                block_size = geometry.logical_block_size
                if size is None:
                    size = data_partition_size(geometry)
                else:
                    # The size comes from a partition on another disk, which can have a smaller logical block size.
                    size = -(-size // block_size) * block_size

                try:
                    # Old TrueNAS systems used the whole disk for the data partition. ZFS requires that the new
                    # partition of a replacement disk is not smaller than the old one, so data_disk_table uses a
                    # smaller alignment when the partition does not fit with 1 MiB alignment.
                    table = data_disk_table(geometry, size)
                except ValueError as e:
                    raise CallError(
                        f"Could not create a partition of {size} bytes on disk {disk} because the disk is too small. "
                        "When you replace or attach a disk, the new disk must be at least as large as the smallest "
                        "ONLINE disk in the vdev. Disks that are not ONLINE are not counted.\n\n"
                        f"{e}"
                    )

                # wipe the disk (quickly) of any existing filesystems
                wipe_quick(fd, block_size)
                write_gpt(fd, geometry, table)
                wipe_partitions(fd, block_size, table.partitions)
                reread_partitions(fd)
        except OSError as e:
            raise CallError(f"Failed formatting disk {disk!r}: {e}")

        if len(self.middleware.call_sync('disk.get_partitions_quick', disk, 10)) != 1:
            # In some rare cases udev does not re-read the partition table correctly; force it
            self.call_sync2(self.s.device.trigger_udev_events, f'/dev/{disk}')
            self.call_sync2(self.s.device.settle_udev_events)
