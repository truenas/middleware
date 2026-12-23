from __future__ import annotations

from collections.abc import Iterator
import contextlib
import glob
import os
import pathlib
import time
from typing import TYPE_CHECKING, Any, NamedTuple

import pyudev
from truenas_pydisk.block import open_disk, read_geometry
from truenas_pydisk.gpt import read_gpt

from middlewared.api.base import BaseModel
from middlewared.api.current import DiskPartitionEntry, QueryOptions
from middlewared.service_exception import CallError
from middlewared.utils.disks_.disk_class import DiskEntry, iterate_disks
from middlewared.utils.filter_list import filter_list

if TYPE_CHECKING:
    from middlewared.service import ServiceContext

# The basic unit of a block I/O is a sector. A sector is
# 512 (2 ** 9) bytes. In sysfs, the files (sector_t type)
# `<disk>/<part>/start` and `<disk>/<part>/size` are
# shown as a multiple of 512 bytes. Most user-space
# tools (fdisk, parted, sfdisk, etc) treat the partition
# offsets in sectors.
BYTES_512 = 512


class DiskListAllPartitionsQueryResult(BaseModel):
    result: list[DiskPartitionEntry] | DiskPartitionEntry | int


class DiskListPartitionsArgs(BaseModel):
    disk: str


class DiskListPartitionsResult(BaseModel):
    result: list[DiskPartitionEntry]


class DiskGetPartitionArgs(BaseModel):
    disk: str


class DiskGetPartitionResult(BaseModel):
    result: DiskPartitionEntry | None


class DiskGetPartitionWithUuidsArgs(BaseModel):
    disk: str
    uuids: list[str]


class DiskGetPartitionWithUuidsResult(BaseModel):
    result: DiskPartitionEntry | None


class PartInfo(NamedTuple):
    # queue/logical_block_size (reported as a multiple of BYTES_512)
    lbs: int
    # starting offset of partition in sectors
    start_sector: int
    # ending offset of partition in sectors
    end_sector: int
    # total partition size in sectors
    total_sectors: int
    # starting offset of partition in bytes
    start_byte: int
    # ending offset of partition in bytes
    end_byte: int
    # total size of partition in bytes
    total_bytes: int


def get_partition_size_info(disk_name: str, s_offset: int, s_size: int) -> PartInfo:
    """Kernel sysfs reports most disk files related to "size" in 512 bytes.
    To properly calculate the starting SECTOR of partitions, you must
    look at logical_block_size (again, reported in 512 bytes) and
    do some calculations. It is _very_ important to do this properly
    since almost all userspace tools that format disks expect partition
    positions to be in sectors."""
    lbs = 0
    with contextlib.suppress(FileNotFoundError, ValueError):
        with open(f"/sys/block/{disk_name}/queue/logical_block_size") as f:
            lbs = int(f.read().strip())

    if not lbs:
        # this should never happen
        raise RuntimeError(f"Logical block size did not exist for disk {disk_name}")

    # important when dealing with 4kn drives
    divisor = lbs // BYTES_512
    # sectors
    start_sector = s_offset // divisor
    total_sectors = s_size // divisor
    end_sector = total_sectors + start_sector - 1
    # bytes
    start_byte = start_sector * lbs
    end_byte = (end_sector * lbs) + lbs - 1
    total_bytes = total_sectors * lbs

    return PartInfo(lbs, start_sector, end_sector, total_sectors, start_byte, end_byte, total_bytes)


def get_disks(name_filters: list[str] | None = None) -> Iterator[DiskEntry]:
    """Yield a `DiskEntry` for each disk detected on the system.

    `name_filters` restricts the result to the named disks. A name takes the form of 'sda' or '/dev/sda'.
    """
    for disk in iterate_disks():
        if name_filters is None or disk.name in name_filters or disk.devpath in name_filters:
            yield disk


def get_dev_size(device: str) -> int | None:
    try:
        dev = pyudev.Devices.from_name(pyudev.Context(), "block", device)
    except pyudev.DeviceNotFoundByNameError:
        return None

    if dev.get("DEVTYPE") not in ("disk", "partition"):
        return None

    return int(dev.attributes.asint("size")) * BYTES_512


def list_partitions(disk: str) -> list[DiskPartitionEntry]:
    parts: list[DiskPartitionEntry] = []
    try:
        bd = pyudev.Devices.from_name(pyudev.Context(), "block", disk)
    except pyudev.DeviceNotFoundByNameError:
        return parts

    if not bd.children:
        return parts

    req_keys = ["ID_PART_ENTRY_" + i for i in ("TYPE", "UUID", "NUMBER", "SIZE")]
    for p in filter(lambda p: all(p.get(k) for k in req_keys), bd.children):
        part_name = get_partition_for_disk(disk, p["ID_PART_ENTRY_NUMBER"])
        pinfo = get_partition_size_info(disk, int(p["ID_PART_ENTRY_OFFSET"]), int(p["ID_PART_ENTRY_SIZE"]))
        encrypted_provider = None
        if dm_slaves := glob.glob(f"/sys/block/dm-*/slaves/{part_name}"):
            encrypted_provider = os.path.join("/dev", dm_slaves[0].split("/")[3])
        parts.append(
            DiskPartitionEntry(
                name=part_name,
                partition_type=p["ID_PART_ENTRY_TYPE"],
                partition_number=int(p["ID_PART_ENTRY_NUMBER"]),
                partition_uuid=p["ID_PART_ENTRY_UUID"],
                disk=disk,
                start_sector=pinfo.start_sector,
                start=pinfo.start_byte,
                end_sector=pinfo.end_sector,
                end=pinfo.end_byte,
                size=pinfo.total_bytes,
                id=part_name,
                path=os.path.join("/dev", part_name),
                encrypted_provider=encrypted_provider,
            )
        )
    return parts


async def list_all_partitions(
    context: ServiceContext,
    filters: list[Any],
    options: QueryOptions,
) -> list[DiskPartitionEntry] | DiskPartitionEntry | int:
    parts: list[DiskPartitionEntry] = []
    for disk in await context.call2(context.s.device.get_disks):
        parts.extend(await context.call2(context.s.disk.list_partitions, disk))
    result: list[DiskPartitionEntry] | DiskPartitionEntry | int = filter_list(
        parts, filters, options, model=DiskPartitionEntry
    )
    return result


async def get_partition_with_uuids(context: ServiceContext, disk: str, uuids: list[str]) -> DiskPartitionEntry | None:
    for part in await context.call2(context.s.disk.list_partitions, disk):
        if part.partition_type in uuids:
            return part
    return None


def get_part_uuid_from_udev(disk: str, part_type: str) -> str | None:
    try:
        bd = pyudev.Devices.from_name(pyudev.Context(), "block", disk)
    except pyudev.DeviceNotFoundByNameError:
        raise CallError(f"Disk {disk!r} not found!")

    for i in bd.children:
        if (pguid := i.get("ID_PART_ENTRY_UUID")) and (tguid := i.get("ID_PART_ENTRY_TYPE")):
            if tguid == part_type:
                return str(pguid)
    return None


def gptid_from_part_type(disk: str, part_type: str, retries: int = 10, sleep_time: float = 0.5) -> str:
    # max time to sleep and retry is 10 * 6.0 (60 seconds)
    # if a drive is taking longer than that to bubble
    # up partition information, we have other problems
    retries = max(min(retries, 10), 2)
    sleep_time = max(min(sleep_time, 6.0), 0.2)
    part_entry_guid_on_disk = None
    # Open the disk read-only. When a disk that was opened for writing is closed,
    # udev removes and adds again the by-partuuid links of the disk.
    with open_disk(f"/dev/{disk.removeprefix('/dev/')}", os.O_RDONLY) as fd:
        table = read_gpt(fd, read_geometry(fd).logical_block_size)
    if table:
        for i in filter(lambda x: x.type_guid == part_type, table.partitions):
            # Let's read directly from the disk to see if there is a
            # partition on it.
            part_entry_guid_on_disk = i.unique_guid
            break

    part = get_part_uuid_from_udev(disk, part_type)
    if part:
        return f"disk/by-partuuid/{part}"

    if not part_entry_guid_on_disk:
        # maybe someone called this on a drive with no GPT partitions
        raise CallError(f"Partition type {part_type} not found on {disk}")

    # udevd's miserable design is built-around the ridiculous
    # notion of symlinks and just willy-nilly removing/re-adding
    # them for seemingly no good reason. (i.e. just open
    # a disk with a gpt parition on it in write mode and close it)
    # For whatever reason, that generates a remove event so the
    # symlink gets torn-down and re-added. Most of the time, this
    # happens in 100th's of a single second. Sometimes, again randomly,
    # this takes many seconds. When it takes many seconds and we're
    # depending on that symlink to exist for ZFS, it's a race condition
    # which ultimately leads to formatting the drive successfully, but
    # failing to create the zpool because the symlink pointing to the
    # block device node doesn't exist at that specific time.
    # SO, if we're at this point it means the block device really has
    # a GPT partition on it and it matches what we expect but the udevd
    # cache has been looked at incorrectly and has decided to remove it.
    # We'll just retry a few times here and hope the sun doesn't have
    # too strong of a solar flare and cause udevd to run off and do dumb
    # things.
    for _ in range(retries):
        if part := get_part_uuid_from_udev(disk, part_type):
            return f"disk/by-partuuid/{part}"
        time.sleep(sleep_time)

    return f"disk/by-partuuid/{part_entry_guid_on_disk}"


def label_to_dev(label: str) -> str | None:
    label_path = os.path.join("/dev", label)
    if not os.path.exists(label_path):
        return None

    dev = os.path.basename(os.path.realpath(label_path))
    if not pathlib.Path(os.path.join("/dev/", dev)).is_block_device():
        return None

    return dev


def label_to_disk(label: str) -> str | None:
    partition_or_disk = label_to_dev(label)
    if partition_or_disk is None:
        return None

    if os.path.exists(os.path.join("/sys/class/block", partition_or_disk, "partition")):
        return get_disk_from_partition(partition_or_disk)
    return partition_or_disk


def get_disk_from_partition(part_name: str) -> str | None:
    if not os.path.exists(os.path.join("/dev", part_name)):
        return None
    try:
        with open(os.path.join("/sys/class/block", part_name, "partition"), "r") as f:
            part_num = f.read().strip()
    except FileNotFoundError:
        return part_name

    if part_name.startswith(("nvme", "pmem")):
        # nvme/pmem partitions would be like nvmen1p1 where disk is nvmen1
        part_num = f"p{part_num}"
    return part_name.rsplit(part_num, 1)[0].strip()


def get_partition_for_disk(disk: str, partition: int | str) -> str:
    if disk.startswith(("nvme", "pmem")):
        # FIXME: This is a hack for nvme/pmem disks, however let's please come up with a better way
        # to link disks with their partitions
        return f"{disk}p{partition}"
    return f"{disk}{partition}"
