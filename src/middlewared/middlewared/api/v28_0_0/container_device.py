from typing import Annotated, Literal, TypeAlias

from pydantic import ConfigDict, Discriminator, Field

from middlewared.api.base import (
    BaseModel,
    Excluded,
    ForUpdateMetaclass,
    MACAddress,
    Multiline,
    NonEmptyString,
    excluded_field,
)

from .filesystem_compatibility import FilesystemCompatibilityPathConsumer

__all__ = [
    "ContainerNICDevice",
    "ContainerUSBDevice",
    "ContainerDeviceType",
    "ContainerFilesystemDevice",
    "ContainerGPUDevice",
    "ContainerDeviceEntry",
    "ContainerDeviceCreate",
    "ContainerDeviceUpdate",
    "ContainerDeviceDeleteOptions",
    "ContainerDeviceOptions",
    "ContainerDevicePathCompatibilityChecksArgs",
    "ContainerDevicePathCompatibilityChecksResult",
    "ContainerDeviceCreateArgs",
    "ContainerDeviceCreateResult",
    "ContainerDeviceUpdateArgs",
    "ContainerDeviceUpdateResult",
    "ContainerDeviceDeleteArgs",
    "ContainerDeviceDeleteResult",
    "ContainerDeviceDiskChoicesArgs",
    "ContainerDeviceDiskChoicesResult",
    "ContainerDeviceNicAttachChoicesArgs",
    "ContainerDeviceNicAttachChoices",
    "ContainerDeviceNicAttachChoicesResult",
    "ContainerDeviceUsbChoicesArgs",
    "ContainerDeviceUsbChoicesResult",
    "USBPassthroughDevice",
    "ContainerDeviceGpuChoicesArgs",
    "ContainerDeviceGpuChoicesResult",
]


class ContainerFilesystemDevice(BaseModel):
    dtype: Literal["FILESYSTEM"] = Field(description="Device type identifier for FILESYSTEM devices.")
    target: NonEmptyString = Field(
        pattern=r"^[^{}]*$",
        description="Path inside the container to mount the source at. Must not contain braces.",
    )
    source: NonEmptyString = Field(
        pattern=r"^[^{}]*$",
        description="Host path to bind-mount into the container. Must reside within a pool (under "
        "`/mnt`) and must not contain braces.",
    )


class ContainerGPUDevice(BaseModel):
    dtype: Literal["GPU"] = Field(description="Device type identifier for GPU devices.")
    gpu_type: Literal["AMD", "INTEL", "NVIDIA"] = Field(description="GPU device type.")
    pci_address: NonEmptyString = Field(description="PCI address of the GPU device on the host system.")


class ContainerNICDevice(BaseModel):
    dtype: Literal["NIC"] = Field(description="Device type identifier for network interface cards.")
    trust_guest_rx_filters: bool = Field(
        default=False,
        description="Whether to trust guest OS receive filter settings for better performance.",
    )
    type_: Literal["E1000", "VIRTIO"] = Field(
        alias="type",
        default="E1000",
        description="Network interface controller type. `E1000` for Intel compatibility, `VIRTIO` for performance.",
    )
    nic_attach: str | None = Field(
        default=None,
        description=(
            "Host network interface or bridge to attach to. `null` when creating a NIC, or when clearing the "
            "attachment of an attached one, selects `lxc.config` `bridge` (or `truenasbr0` when that is `null`), and "
            "that name is stored. A NIC already stored as `null` attaches as a macvlan to the interface that carries "
            "the default route."
        ),
    )
    mac: MACAddress | None = Field(
        default=None,
        description="MAC address for the virtual network interface. `null` for auto-generation.",
    )


class USBAttributes(BaseModel):
    vendor_id: NonEmptyString = Field(
        pattern="^0x.*",
        description="USB vendor identifier in hexadecimal format (e.g., '0x1d6b' for Linux Foundation).",
    )
    product_id: NonEmptyString = Field(
        pattern="^0x.*",
        description="USB product identifier in hexadecimal format (e.g., '0x0002' for 2.0 root hub).",
    )


class ContainerUSBDevice(BaseModel):
    dtype: Literal["USB"] = Field(description="Device type identifier for USB devices.")
    usb: USBAttributes | None = Field(
        default=None,
        description="USB device attributes for identification. `null` for USB host controller only.",
    )
    device: NonEmptyString | None = Field(
        default=None,
        description="Host USB device path to pass through. `null` for controller only.",
    )


ContainerDeviceType: TypeAlias = Annotated[
    ContainerFilesystemDevice | ContainerGPUDevice | ContainerNICDevice | ContainerUSBDevice, Discriminator("dtype")
]


class ContainerDeviceEntry(BaseModel):
    id: int = Field(description="Unique identifier for the containers device.")
    attributes: ContainerDeviceType = Field(description="Device-specific configuration attributes.")
    container: int = Field(description="ID of the container this device belongs to.")


class ContainerDeviceCreate(ContainerDeviceEntry):
    id: Excluded = excluded_field()


class ContainerDeviceOptions(BaseModel):
    force_path_conflicts: bool = Field(
        default=True,  # FIXME: Set to False when UI part is ready
        description="Proceed even if the path is also used by another conflicting consumer. Without it, such a path is "
        "rejected and the conflicting consumers are named.",
    )


class ContainerDevicePathCompatibilityChecksArgs(BaseModel):
    paths: list[NonEmptyString] = Field(description="The host paths a container wants to use.")


class ContainerDevicePathCompatibilityChecksResult(BaseModel):
    result: dict[str, list[FilesystemCompatibilityPathConsumer]] = Field(
        description="Every path with the consumers that conflict with a container on it. "
        "The list is empty when none does.",
    )


class ContainerDeviceCreateArgs(BaseModel):
    container_device_create: ContainerDeviceCreate = Field(description="Container device creation parameters.")
    options: ContainerDeviceOptions = Field(
        default=ContainerDeviceOptions(), description="Options for the path the device uses."
    )

    @classmethod
    def from_previous(cls, value):
        value["options"] = {"force_path_conflicts": True}
        return value


class ContainerDeviceCreateResult(BaseModel):
    result: ContainerDeviceEntry = Field(description="The newly created container device configuration.")


class ContainerDeviceUpdate(ContainerDeviceCreate, metaclass=ForUpdateMetaclass):
    # This will still get validated when update itself is called based off how we have
    # logic to validate different device types
    attributes: dict


class ContainerDeviceUpdateArgs(BaseModel):
    id: int = Field(description="ID of the container device to update.")
    container_device_update: ContainerDeviceUpdate = Field(
        description="Updated configuration for the container device.",
    )
    options: ContainerDeviceOptions = Field(
        default=ContainerDeviceOptions(), description="Options for the path the device uses."
    )

    @classmethod
    def from_previous(cls, value):
        value["options"] = {"force_path_conflicts": True}
        return value


class ContainerDeviceUpdateResult(BaseModel):
    result: ContainerDeviceEntry = Field(description="The updated container device configuration.")


class ContainerDeviceDeleteOptions(BaseModel):
    force: bool = Field(default=False, description="Force deletion even if the device is in use.")
    raw_file: bool = Field(default=False, description="Delete the underlying raw disk file when removing the device.")
    zvol: bool = Field(default=False, description="Delete the underlying ZFS volume when removing the device.")


class ContainerDeviceDeleteArgs(BaseModel):
    id: int = Field(description="ID of the container device to delete.")
    options: ContainerDeviceDeleteOptions = Field(
        default=ContainerDeviceDeleteOptions(),
        description="Options controlling the device deletion process.",
    )


class ContainerDeviceDeleteResult(BaseModel):
    result: bool = Field(description="Whether the container device was successfully deleted.")


class ContainerDeviceDiskChoicesArgs(BaseModel):
    pass


class ContainerDeviceDiskChoices(BaseModel):
    model_config = ConfigDict(extra="allow")


class ContainerDeviceDiskChoicesResult(BaseModel):
    result: ContainerDeviceDiskChoices = Field(
        description="Available disk devices and storage volumes for container attachment.",
    )


class ContainerDeviceNicAttachChoicesArgs(BaseModel):
    pass


class ContainerDeviceNicAttachChoices(BaseModel):
    BRIDGE: list[str] = Field(description="Available bridge interfaces for NIC attachment.")
    MACVLAN: list[str] = Field(description="Available parent interfaces for creating MACVLAN NIC devices.")


class ContainerDeviceNicAttachChoicesResult(BaseModel):
    result: ContainerDeviceNicAttachChoices = Field(description="Available NIC attach choices.")


class USBCapability(BaseModel):
    product: str | None = Field(description="USB product name. `null` if not available.")
    product_id: str | None = Field(description="USB product identifier. `null` if not available.")
    vendor: str | None = Field(description="USB vendor name. `null` if not available.")
    vendor_id: str | None = Field(description="USB vendor identifier. `null` if not available.")
    bus: str | None = Field(description="USB bus number. `null` if not available.")
    device: str | None = Field(description="USB device number on bus. `null` if not available.")


class USBPassthroughDevice(BaseModel):
    capability: USBCapability = Field(description="USB device capability and identification information.")
    available: bool = Field(description="Whether the USB device is available for passthrough to virtual machines.")
    error: Multiline[str] | None = Field(
        description="Error message if the device cannot be used for passthrough. `null` if no error.",
    )
    description: Multiline[str] = Field(description="Human-readable description of the USB device.")


class ContainerDeviceUsbChoicesArgs(BaseModel):
    pass


class ContainerDeviceUsbChoicesResult(BaseModel):
    result: dict[str, USBPassthroughDevice] = Field(
        description="Object of available USB devices for passthrough with their detailed information.",
    )


class ContainerDeviceGpuChoicesArgs(BaseModel):
    pass


class ContainerDeviceGpuChoicesResult(BaseModel):
    result: dict[str, str] = Field(description="Available GPU(s) for container attachment.")
