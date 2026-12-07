from __future__ import annotations

from collections.abc import Iterator
import re
from typing import TYPE_CHECKING, Any, Literal, overload

import libsgio
import pyudev

from middlewared.api.current import DeviceDisk, DeviceDiskPartition
from middlewared.plugins.disk_.disk_info import get_partition_size_info
from middlewared.utils.disks import (
    DISKS_TO_IGNORE,
    get_disk_lunid_from_block_device,
    get_disk_serial_from_block_device,
)
from middlewared.utils.disks_.identifier import join_serial_lunid

if TYPE_CHECKING:
    from middlewared.service import ServiceContext

RE_NVME_PRIV = re.compile(r"nvme[0-9]+c")
ISCSI_DEV_PATH = re.compile(
    r"/devices/platform/host[0-9]+/session[0-9]+/target[0-9]+:[0-9]+:[0-9]+/[0-9]+:[0-9]+:[0-9]+:[0-9]+/block/.*"
)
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
        if dev.sys_name.startswith(DISKS_TO_IGNORE) or RE_NVME_PRIV.match(dev.sys_name):
            continue

        if ISCSI_DEV_PATH.match(dev.device_path):
            continue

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
        rotationrate = get_rotation_rate(context, f"/dev/{dev.sys_name}")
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


def get_rotation_rate(context: ServiceContext, device_path: str) -> int | None:
    try:
        rotation_rate: int = libsgio.SCSIDevice(device_path).rotation_rate()
    except Exception:
        if device_path not in DISK_ROTATION_ERROR_LOG_CACHE:
            DISK_ROTATION_ERROR_LOG_CACHE.add(device_path)
            context.logger.error("Ioctl failed while retrieving rotational rate for disk %s", device_path)
        return None

    DISK_ROTATION_ERROR_LOG_CACHE.discard(device_path)

    # 0 = not reported, 1 = SSD
    if rotation_rate in (0, 1):
        return None

    return rotation_rate
