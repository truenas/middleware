from __future__ import annotations

import errno
import os
import pathlib
from typing import TYPE_CHECKING

from truenas_pydisk.block import open_disk, read_geometry, reread_partitions, wipe_partitions, wipe_quick
from truenas_pydisk.gpt import data_disk_table, data_partition_size, write_gpt

from middlewared.service_exception import CallError

if TYPE_CHECKING:
    from middlewared.service import ServiceContext


def get_data_partition_size(disk: str, partition_start: int = 0) -> int:
    # The size that disk.format gives a new data partition, less any preceding partitions
    with open_disk(f"/dev/{disk}", os.O_RDONLY) as fd:
        return data_partition_size(read_geometry(fd)) - partition_start


def format_disk(context: ServiceContext, disk: str, size: int | None = None) -> None:
    sysfs = pathlib.Path(f"/sys/class/block/{disk}")
    if not sysfs.exists():
        raise CallError(f"Unable to retrieve disk details for {disk!r}")

    is_dif = next(sysfs.glob("device/scsi_disk/*/protection_type"), None)
    if is_dif is not None and is_dif.read_text().strip() != "0":
        # 0 == disabled, > 0 enabled
        raise CallError(f"Disk: {disk!r} is incorrectly formatted with Data Integrity Feature (DIF).")

    try:
        with open_disk(f"/dev/{disk}") as fd:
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
            try:
                reread_partitions(fd)
            except OSError as e:
                if e.errno != errno.EBUSY:
                    raise
    except OSError as e:
        raise CallError(f"Failed formatting disk {disk!r}: {e}")

    if len(context.call_sync2(context.s.disk.get_partitions_quick, disk, 10)) != 1:
        # In some rare cases udev does not re-read the partition table correctly; force it
        context.call_sync2(context.s.device.trigger_udev_events, f"/dev/{disk}")
        context.call_sync2(context.s.device.settle_udev_events)
