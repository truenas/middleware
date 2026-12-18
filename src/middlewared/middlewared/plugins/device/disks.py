from __future__ import annotations

from collections.abc import Iterator
import os
from typing import TYPE_CHECKING, Any, Literal, overload

import pyudev
from truenas_pydisk.block import open_disk
from truenas_pydisk.info import cached_rotation_rate, is_disk, join_serial_lunid
from truenas_pydisk.scsi import read_rotation_rate

from middlewared.api.current import DeviceDisk, DeviceDiskPartition
from middlewared.plugins.disk_.disk_info import get_partition_size_info
from middlewared.utils.disks import get_disk_lunid_from_block_device, get_disk_serial_from_block_device

if TYPE_CHECKING:
    from middlewared.service import ServiceContext

DISK_ROTATION_ERROR_LOG_CACHE: set[str] = set()


@overload
def safe_retrieval[T](prop: Any, key: str, default: T, as_int: Literal[True]) -> int | T: ...
@overload
def safe_retrieval[T](prop: Any, key: str, default: T, as_int: Literal[False] = False) -> str | T: ...
def safe_retrieval[T](prop: Any, key: str, default: T, as_int: bool = False) -> str | int | T:
    value = prop.get(key)
    if value is None:
        return default

    if isinstance(value, bytes):
        value = value.decode()

    value = value.strip()
    if as_int:
        return int(value)

    return str(value)


def iter_disk_devices(context: pyudev.Context) -> Iterator[Any]:
    for dev in context.list_devices(subsystem="block", DEVTYPE="disk"):
        if is_disk(dev.sys_name):
            yield dev


def get_disks(context: ServiceContext, get_partitions: bool) -> dict[str, DeviceDisk]:
    udev_context = pyudev.Context()
    disks = {}
    for dev in iter_disk_devices(udev_context):
        try:
            disks[dev.sys_name] = get_disk_details(context, udev_context, dev, get_partitions)
        except Exception:
            context.logger.debug("Failed to retrieve disk details for %s", dev.sys_name, exc_info=True)

    return disks


def get_disk_serials(context: ServiceContext) -> dict[str, str]:
    serials = {}
    for dev in iter_disk_devices(pyudev.Context()):
        try:
            serials[dev.sys_name] = get_disk_serial_from_block_device(dev)
        except Exception:
            context.logger.debug("Failed to retrieve disk serial for %s", dev.sys_name, exc_info=True)

    return serials


def get_disk(context: ServiceContext, name: str, get_partitions: bool) -> DeviceDisk | None:
    udev_context = pyudev.Context()
    try:
        block_device = pyudev.Devices.from_name(udev_context, "block", name)
        return get_disk_details(context, udev_context, block_device, get_partitions)
    except pyudev.DeviceNotFoundByNameError:
        return None
    except Exception:
        context.logger.debug("Failed to retrieve disk details for %s", name, exc_info=True)
        return None


def get_disk_partitions(context: ServiceContext, dev: Any) -> list[DeviceDiskPartition]:
    parts = []
    keys = ("ID_PART_ENTRY_TYPE", "ID_PART_ENTRY_UUID", "ID_PART_ENTRY_NUMBER", "ID_PART_ENTRY_SIZE")
    parent = dev.sys_name
    for i in filter(lambda x: all(x.get(k) for k in keys), dev.children):
        part_num = int(i["ID_PART_ENTRY_NUMBER"])
        part_name = context.middleware.call_sync("disk.get_partition_for_disk", parent, part_num)
        pinfo = get_partition_size_info(parent, int(i["ID_PART_ENTRY_OFFSET"]), int(i["ID_PART_ENTRY_SIZE"]))
        encrypted_provider = None
        for attr in filter(lambda x: x.startswith("holders/md"), i.attributes.available_attributes):
            # looks like `holders/md123`
            encrypted_provider = f"/dev/{attr.split('/', 1)[1].strip()}"
            break

        parts.append(
            DeviceDiskPartition(
                name=part_name,
                id=part_name,
                path=f"/dev/{parent}",
                disk=parent,
                fs_label=i.get("ID_FS_LABEL"),
                partition_type=i["ID_PART_ENTRY_TYPE"],
                partition_number=part_num,
                partition_uuid=i["ID_PART_ENTRY_UUID"],
                start_sector=pinfo.start_sector,
                end_sector=pinfo.end_sector,
                start=pinfo.start_byte,
                end=pinfo.end_byte,
                size=pinfo.total_bytes,
                encrypted_provider=encrypted_provider,
            )
        )

    return parts


def get_disk_details(
    context: ServiceContext, udev_context: pyudev.Context, dev: Any, get_partitions: bool
) -> DeviceDisk:
    blocks = safe_retrieval(dev.attributes, "size", None, True)
    serial = get_disk_serial_from_block_device(dev)
    model = safe_retrieval(dev.properties, "ID_MODEL", None)
    vendor = safe_retrieval(dev.properties, "ID_VENDOR", None)
    subsystem = safe_retrieval(dev.parent.properties, "SUBSYSTEM", "")
    hctl = safe_retrieval(dev.parent.properties, "DEVPATH", "").split("/")[-1]
    lunid = get_disk_lunid_from_block_device(dev)

    if dev.sys_name.startswith("nvme") or (vendor and vendor.lower().strip() == "nvme"):
        driver = "nvme"
    else:
        driver = safe_retrieval(dev.parent.properties, "DRIVER", "")

    size = None
    if blocks:
        size = blocks * 512

    if safe_retrieval(dev.attributes, "queue/rotational", None) == "1":
        disk_type: Literal["HDD", "SSD"] = "HDD"
        rotationrate = get_rotation_rate(context, dev.sys_name)
    else:
        disk_type = "SSD"
        rotationrate = None

    parts = []
    if get_partitions:
        parts = get_disk_partitions(context, dev)

    return DeviceDisk(
        name=dev.sys_name,
        sectorsize=safe_retrieval(dev.attributes, "queue/logical_block_size", None, True),
        number=dev.device_number,
        subsystem=subsystem,
        driver=driver,
        hctl=hctl,
        size=size,
        mediasize=size,
        vendor=vendor,
        ident=serial,
        serial=serial,
        model=model,
        descr=model,
        lunid=lunid,
        bus=safe_retrieval(dev.properties, "ID_BUS", "UNKNOWN").upper(),
        type=disk_type,
        blocks=blocks,
        serial_lunid=join_serial_lunid(serial, lunid),
        rotationrate=rotationrate,
        stripesize=None,
        parts=parts,
        dif=is_dif_formatted(udev_context, subsystem, hctl),
    )


def is_dif_formatted(udev_context: pyudev.Context, subsystem: str, hctl: str) -> bool:
    """
    DIF is a feature added to the SCSI Standard. It adds 8 bytes to the end of each sector on disk.
    It increases the size of the commonly-used 512-byte disk block from 512 to 520 bytes. The extra bytes comprise
    the Data Integrity Field (DIF). The basic idea is that the HBA will calculate a checksum value for the data
    block on writes, and store it in the DIF. The storage device will confirm the checksum on receive, and store
    the data plus checksum. On a read, the checksum will be checked by the storage device and by the receiving HBA.

    The Data Integrity Extension (DIX) allows this check to move up the stack: the application calculates the
    checksum and passes it to the HBA, to be appended to the 512 byte data block. This provides a full end-to-end
    data integrity check.

    With support from the HBA, this means checksums will be computed/verified by the HBA for every block. This is
    redundant and a waste of bus bandwidth with ZFS. These disks should be reformatted to use a normal sector size
    without protection information before a pool can be created.
    """
    if subsystem != "scsi" or hctl.count(":") != 3:
        return False

    try:
        dev = pyudev.Devices.from_path(udev_context, f"/sys/class/scsi_disk/{hctl}")
    except Exception:
        # Logging this spams the log, so ignore it.
        return False

    return bool(safe_retrieval(dev.attributes, "protection_type", 0, True))


def get_rotation_rate(context: ServiceContext, name: str) -> int | None:
    if (rotation_rate := cached_rotation_rate(name)) is None:
        try:
            with open_disk(f"/dev/{name}", os.O_RDONLY) as fd:
                rotation_rate = read_rotation_rate(fd)
        except Exception:
            if name not in DISK_ROTATION_ERROR_LOG_CACHE:
                DISK_ROTATION_ERROR_LOG_CACHE.add(name)
                context.logger.error("Ioctl failed while retrieving rotational rate for disk %s", name)
            return None

        DISK_ROTATION_ERROR_LOG_CACHE.discard(name)

    # 0 is a disk that does not rotate or that reports no valid rate.
    return rotation_rate or None
