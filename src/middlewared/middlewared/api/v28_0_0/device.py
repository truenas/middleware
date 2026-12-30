from typing import Literal

from pydantic import ConfigDict, Field

from middlewared.api.base import BaseModel, Multiline

__all__ = [
    "DeviceDisk",
    "DeviceDiskPartition",
    "DeviceGetInfoArgs",
    "DeviceGetInfoDisk",
    "DeviceGetInfoOther",
    "DeviceGetInfoResult",
    "GPUInfo",
    "SerialInfo",
]


class SerialInfo(BaseModel):
    name: str = Field(description="Device name for the serial port.")
    location: str = Field(description="Physical location or path of the serial device.")
    drivername: str = Field(description="Name of the kernel driver handling this serial device.")
    start: str = Field(description="Starting address or identifier for the serial device.")
    description: Multiline[str] = Field(description="Human-readable description of the serial device.")


class GPUInfoAddr(BaseModel):
    pci_slot: str = Field(description="PCI slot identifier for the GPU.")
    domain: str = Field(description="PCI domain number.")
    bus: str = Field(description="PCI bus number.")
    slot: str = Field(description="PCI slot number.")


class GPUInfoDevice(BaseModel):
    pci_id: str = Field(description="PCI device identifier.")
    pci_slot: str = Field(description="PCI slot location.")
    vm_pci_slot: str = Field(description="Virtual machine PCI slot mapping.")


class GPUInfo(BaseModel):
    addr: GPUInfoAddr = Field(description="PCI address information for the GPU.")
    description: Multiline[str] = Field(description="Human-readable description of the GPU.")
    devices: list[GPUInfoDevice] = Field(description="Array of PCI devices associated with this GPU.")
    vendor: str | None = Field(description="GPU vendor name or `null` if unknown.")
    available_to_host: bool = Field(description="Whether the GPU is available for use by the host system.")
    uses_system_critical_devices: bool = Field(
        description="Whether the GPU uses devices critical for system operation.",
    )
    critical_reason: Multiline[str] | None = Field(
        description="Reason why GPU is considered critical or `null` if not critical.",
    )

    model_config = ConfigDict(extra="allow")


class DeviceDiskPartition(BaseModel):
    name: str = Field(description="Partition device name.")
    id: str = Field(description="Partition identifier. It is the same as `name`.")
    path: str = Field(description="Device path of the parent disk.")
    disk: str = Field(description="Name of the parent disk.")
    fs_label: str | None = Field(description="Filesystem label or `null` if there is none.")
    partition_type: str = Field(description="GPT partition type GUID.")
    partition_number: int = Field(description="Partition number on the disk.")
    partition_uuid: str = Field(description="GPT partition unique GUID.")
    start_sector: int = Field(description="First sector of the partition.")
    end_sector: int = Field(description="Last sector of the partition.")
    start: int = Field(description="Start of the partition in bytes.")
    end: int = Field(description="End of the partition in bytes.")
    size: int = Field(description="Size of the partition in bytes.")
    encrypted_provider: str | None = Field(
        description="Path of the MD device that holds this partition or `null` if there is none.",
    )


class DeviceDisk(BaseModel):
    name: str = Field(description="Disk device name.")
    sectorsize: int | None = Field(description="Logical sector size in bytes or `null` if unknown.")
    number: int = Field(description="Device number of the disk.")
    subsystem: str = Field(description="Kernel subsystem of the parent device.")
    driver: str = Field(description="Kernel driver of the parent device.")
    hctl: str = Field(description="SCSI host, channel, target and LUN of the disk.")
    size: int | None = Field(description="Disk size in bytes or `null` if unknown.")
    mediasize: int | None = Field(description="Disk size in bytes or `null` if unknown. It is the same as `size`.")
    vendor: str | None = Field(description="Disk vendor or `null` if unknown.")
    ident: str = Field(description="Disk serial number. It is the same as `serial`.")
    serial: str = Field(description="Disk serial number.")
    model: str | None = Field(description="Disk model or `null` if unknown.")
    descr: str | None = Field(description="Disk description or `null` if unknown. It is the same as `model`.")
    lunid: str | None = Field(description="Logical unit identifier or `null` if unknown.")
    bus: str = Field(description="Bus that connects the disk.")
    type: Literal["HDD", "SSD"] = Field(description="Disk type.")
    blocks: int | None = Field(description="Disk size in 512-byte blocks or `null` if unknown.")
    serial_lunid: str | None = Field(
        description="Disk serial number joined with the logical unit identifier or `null` if unknown.",
    )
    rotationrate: int | None = Field(description="Rotation rate in RPM or `null` if the disk does not report it.")
    stripesize: None = Field(description="Not used. It is always `null`.")
    parts: list[DeviceDiskPartition] = Field(description="Disk partitions. It is empty unless partitions are queried.")
    dif: bool = Field(description="Whether the disk uses Data Integrity Field (DIF) formatting.")


class DeviceGetInfoDisk(BaseModel):
    type: Literal["DISK"] = Field(description="Get disk info.")
    get_partitions: bool = Field(
        default=False,
        description=(
            "If set, query partition information for the disks. **NOTE: This can be expensive on systems with a large "
            "number of disks present.**"
        ),
    )
    serials_only: bool = Field(
        default=False,
        description="If set, query _ONLY_ serial information for the disks (overrides `get_partitions`).",
    )


class DeviceGetInfoOther(BaseModel):
    type: Literal["SERIAL", "GPU"] = Field(description="Get info for either serial devices or GPUs.")


class DeviceGetInfoArgs(BaseModel):
    data: DeviceGetInfoDisk | DeviceGetInfoOther = Field(
        description="Device information query parameters specifying type and options.",
    )


class DeviceGetInfoResult(BaseModel):
    result: dict[str, str] | dict[str, DeviceDisk] | list[SerialInfo] | list[GPUInfo] = Field(
        description='Return an object if `type="DISK"` or an array otherwise.',
    )
