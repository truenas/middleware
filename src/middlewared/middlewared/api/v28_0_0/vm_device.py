from typing import Annotated, Literal, TypeAlias

from middlewared.api.base import (
    Field,
    IPvAnyAddress,
    MACAddress,
    Multiline,
    NonEmptyString,
    OneOf,
    Secret,
    model,
)

__all__ = [
    "VMCDROMDevice",
    "VMDisplayDevice",
    "VMISCSIDiskDevice",
    "VMISCSIDiskTarget",
    "VMNICDevice",
    "VMNICPciAddress",
    "VMPCIDevice",
    "VMRAWDevice",
    "VMDiskDevice",
    "VMUSBDevice",
    "VMDeviceType",
    "VMDeviceEntry",
    "VMDeviceCreateArgs",
    "VMDeviceCreateResult",
    "VMDeviceUpdateArgs",
    "VMDeviceUpdateResult",
    "VMDeviceDeleteArgs",
    "VMDeviceDeleteResult",
    "VMDeviceDiskChoicesArgs",
    "VMDeviceDiskChoicesResult",
    "VMDeviceIotypeChoicesArgs",
    "VMDeviceIotypeChoicesResult",
    "VMDeviceNicAttachChoicesArgs",
    "VMDevicePassthroughDevice",
    "VMDevicePassthroughInfo",
    "VMDeviceNicAttachChoicesResult",
    "VMDeviceBindChoicesArgs",
    "VMDeviceBindChoicesResult",
    "VMDevicePassthroughDeviceArgs",
    "VMDevicePassthroughDeviceResult",
    "VMDeviceIommuEnabledArgs",
    "VMDeviceIommuEnabledResult",
    "VMDevicePassthroughDeviceChoicesArgs",
    "VMDevicePassthroughDeviceChoicesResult",
    "VMDeviceUsbPassthroughDeviceArgs",
    "VMDeviceUsbPassthroughDeviceResult",
    "VMDeviceUsbPassthroughChoicesArgs",
    "VMDeviceUsbPassthroughChoicesResult",
    "VMDeviceUsbControllerChoicesArgs",
    "VMDeviceUsbControllerChoicesResult",
    "VMDeviceConvertArgs",
    "VMDeviceConvertResult",
    "USBPassthroughInfo",
    "VMDeviceCreate",
    "VMDeviceVirtualSize",
    "VMDeviceVirtualSizeArgs",
    "VMDeviceVirtualSizeResult",
    "VMDeviceDeleteOptions",
    "VMDeviceUpdate",
    "VMDeviceNicAttachChoices",
    "VMDeviceIotypeChoices",
    "VMDeviceConvert",
]


@model
class VMCDROMDevice:
    dtype: Literal["CDROM"] = Field(description="Device type identifier for CD-ROM/DVD devices.")
    path: NonEmptyString = Field(
        pattern=r"^[^{}]*$",
        description='Path must not contain "{", "}" characters, and it should start with "/mnt/".',
    )


@model
class VMDisplayDevice:
    dtype: Literal["DISPLAY"] = Field(description="Device type identifier for display/graphics devices.")
    resolution: Literal[
        "1920x1200",
        "1920x1080",
        "1600x1200",
        "1600x900",
        "1400x1050",
        "1280x1024",
        "1280x720",
        "1024x768",
        "800x600",
        "640x480",
    ] = Field(default="1024x768", description="Screen resolution for the virtual display.")
    port: int | None = Field(
        default=None,
        ge=5900,
        le=65535,
        description="VNC/SPICE port number for remote display access. `null` for auto-assignment.",
    )
    web_port: int | None = Field(
        default=None,
        description="Web-based display access port number. `null` for auto-assignment.",
    )
    bind: NonEmptyString = Field(default="127.0.0.1", description="IP address to bind the display server to.")
    wait: bool = Field(default=False, description="Whether to wait for a client connection before starting the VM.")
    password: Secret[str | None] = Field(default=None, description="Password for display server authentication.")
    web: bool = Field(default=True, description="Whether to enable web-based display access.")
    type_: Literal["SPICE", "VNC"] = Field(api_name="type", default="SPICE", description="Display protocol type.")


@model
class VMNICPciAddress:
    bus: int = Field(ge=1, le=255, description="PCI bus number. Must be >= 1; bus 0 is the root complex.")
    slot: int = Field(
        ge=0,
        le=31,
        description="PCI slot number (0-31). No default: correct value depends on machine type.",
    )
    function: int = Field(default=0, ge=0, le=7, description="PCI function number (0-7).")
    domain: int = Field(
        default=0,
        ge=0,
        le=0,
        description="PCI domain number. Must be 0; multi-segment topologies are not supported.",
    )


@model
class VMNICDevice:
    dtype: Literal["NIC"] = Field(description="Device type identifier for network interface cards.")
    trust_guest_rx_filters: bool = Field(
        default=False,
        description="Whether to trust guest OS receive filter settings for better performance.",
    )
    type_: Literal["E1000", "VIRTIO"] = Field(
        api_name="type",
        default="E1000",
        description="Network interface controller type. `E1000` for Intel compatibility, `VIRTIO` for performance.",
    )
    nic_attach: str | None = Field(
        default=None,
        description="Host network interface or bridge to attach to. `null` for no attachment.",
    )
    mac: MACAddress | None = Field(
        default=None,
        description="MAC address for the virtual network interface. `null` for auto-generation.",
    )
    pci_address: VMNICPciAddress | None = Field(
        default=None,
        description=(
            "Pin this NIC to a specific PCI controller bus rather than letting libvirt auto-assign an address. "
            "`null` for automatic assignment."
        ),
    )


@model
class VMPCIDevice:
    dtype: Literal["PCI"] = Field(description="Device type identifier for PCI passthrough devices.")
    pptdev: NonEmptyString = Field(description="Host PCI device identifier to pass through to the VM.")


@model
class VMRAWDevice:
    dtype: Literal["RAW"] = Field(description="Device type identifier for raw disk devices.")
    path: NonEmptyString = Field(
        pattern="^[^{}]*$",
        description="Filesystem path to the raw disk device or image file.",
    )
    type_: Literal["AHCI", "VIRTIO"] = Field(
        api_name="type",
        default="AHCI",
        description="Disk controller interface type. AHCI for compatibility, VIRTIO for performance.",
    )
    exists: bool = Field(default=False, description="Whether the disk file already exists or should be created.")
    boot: bool = Field(default=False, description="Whether this disk should be marked as bootable.")
    size: int | None = Field(
        default=None,
        description="Size of the disk in bytes. Required if creating a new disk file.",
    )
    logical_sectorsize: Literal[None, 512, 4096] | None = Field(
        default=None,
        description="Logical sector size for the disk. `null` for default.",
    )
    physical_sectorsize: Literal[None, 512, 4096] | None = Field(
        default=None,
        description="Physical sector size for the disk. `null` for default.",
    )
    iotype: Literal["NATIVE", "THREADS", "IO_URING"] = Field(
        default="THREADS",
        description="I/O backend type for disk operations.",
    )
    serial: NonEmptyString | None = Field(
        default=None,
        description="Serial number to assign to the virtual disk. `null` for auto-generated.",
    )


@model
class VMDiskDevice:
    dtype: Literal["DISK"] = Field(description="Device type identifier for virtual disk devices.")
    path: NonEmptyString | None = Field(
        default=None,
        description="Path to existing disk file or ZFS volume. `null` if creating a new ZFS volume.",
    )
    type_: Literal["AHCI", "VIRTIO"] = Field(
        api_name="type",
        default="AHCI",
        description="Disk controller interface type. AHCI for compatibility, VIRTIO for performance.",
    )
    create_zvol: bool = Field(default=False, description="Whether to create a new ZFS volume for this disk.")
    zvol_name: str | None = Field(
        default=None,
        description="Name for the new ZFS volume. Required if `create_zvol` is true.",
    )
    zvol_volsize: int | None = Field(
        default=None,
        description="Size of the new ZFS volume in bytes. Required if `create_zvol` is true.",
    )
    logical_sectorsize: Literal[None, 512, 4096] | None = Field(
        default=None,
        description="Logical sector size for the disk. `null` for default.",
    )
    physical_sectorsize: Literal[None, 512, 4096] | None = Field(
        default=None,
        description="Physical sector size for the disk. `null` for default.",
    )
    iotype: Literal["NATIVE", "THREADS", "IO_URING"] = Field(
        default="THREADS",
        description="I/O backend type for disk operations.",
    )
    serial: NonEmptyString | None = Field(
        default=None,
        description="Serial number to assign to the virtual disk. `null` for auto-generated.",
    )

    def verify(self) -> None:
        if self.path is not None and self.create_zvol is True:
            raise ValueError("Path should not be provided if create_zvol is set")
        if self.path is None and self.create_zvol is None:
            raise ValueError("Either `path` or `create_zvol` should be set")
        if self.path is None and self.create_zvol is False:
            raise ValueError("Path must be specified if create_zvol is not set")


@model
class USBAttributes:
    vendor_id: NonEmptyString = Field(
        pattern="^0x.*",
        description="USB vendor identifier in hexadecimal format (e.g., '0x1d6b' for Linux Foundation).",
    )
    product_id: NonEmptyString = Field(
        pattern="^0x.*",
        description="USB product identifier in hexadecimal format (e.g., '0x0002' for 2.0 root hub).",
    )


@model
class VMUSBDevice:
    dtype: Literal["USB"] = Field(description="Device type identifier for USB devices.")
    usb: USBAttributes | None = Field(
        default=None,
        description="USB device attributes for identification. `null` for USB host controller only.",
    )
    controller_type: Literal[
        "piix3-uhci",
        "piix4-uhci",
        "ehci",
        "ich9-ehci1",
        "vt82c686b-uhci",
        "pci-ohci",
        "nec-xhci",
        "qemu-xhci",
    ] = Field(default="nec-xhci", description="USB controller type for the virtual machine.")
    device: NonEmptyString | None = Field(
        default=None,
        description="Host USB device path to pass through. `null` for controller only.",
    )


@model
class VMISCSIDiskTarget:
    iqn: NonEmptyString = Field(description="iSCSI Qualified Name of the target.")
    luns: list[int] = Field(
        default=[0],
        min_length=1,
        description="LUN numbers to access on this target.",
    )


@model
class VMISCSIDiskDevice:
    dtype: Literal["ISCSI_DISK"] = Field(description="Device type identifier for iSCSI disk devices.")
    portal_address: IPvAnyAddress = Field(
        description="IP address of the iSCSI target portal.",
    )
    targets: list[VMISCSIDiskTarget] = Field(
        min_length=1,
        description="iSCSI targets to attach, one entry per target IQN.",
    )
    initiator_iqn: NonEmptyString = Field(
        description="IQN identifying this VM as an iSCSI initiator.",
    )
    controller_slot: int = Field(
        default=0x15,
        ge=1,
        le=30,
        description=(
            "PCI slot for the virtio-scsi-pci controller on the root bus (pcie.0 on q35/aarch64, "
            "pci.0 on i440fx). Conflicts with other explicitly-placed devices are detected at "
            "device creation time."
        ),
    )


VMDeviceType: TypeAlias = Annotated[
    VMCDROMDevice
    | VMDisplayDevice
    | VMISCSIDiskDevice
    | VMNICDevice
    | VMPCIDevice
    | VMRAWDevice
    | VMDiskDevice
    | VMUSBDevice,
    OneOf("dtype"),
]


# VM Device Service models


@model
class VMDeviceEntry:
    id: int = Field(description="Unique identifier for the VM device.")
    attributes: VMDeviceType = Field(description="Device-specific configuration attributes.")
    vm: int = Field(description="ID of the virtual machine this device belongs to.")
    order: int = Field(description="Boot order priority for this device (lower numbers boot first).")


@model(omit=("id",))
class VMDeviceCreate(VMDeviceEntry):
    order: int | None = Field(
        default=None,
        description="Boot order priority for this device. `null` for automatic assignment.",
    )


@model
class VMDeviceCreateArgs:
    vm_device_create: VMDeviceCreate = Field(description="VM device creation parameters.")


@model
class VMDeviceCreateResult:
    result: VMDeviceEntry = Field(description="The newly created VM device configuration.")


@model(update=True)
class VMDeviceUpdate(VMDeviceCreate):
    # This will still get validated when update itself is called based off how we have
    # logic to validate different device types
    attributes: dict


@model
class VMDeviceUpdateArgs:
    id: int = Field(description="ID of the VM device to update.")
    vm_device_update: VMDeviceUpdate = Field(description="Updated configuration for the VM device.")


@model
class VMDeviceUpdateResult:
    result: VMDeviceEntry = Field(description="The updated VM device configuration.")


@model
class VMDeviceDeleteOptions:
    force: bool = Field(default=False, description="Force deletion even if the device is in use.")
    raw_file: bool = Field(default=False, description="Delete the underlying raw disk file when removing the device.")
    zvol: bool = Field(default=False, description="Delete the underlying ZFS volume when removing the device.")


@model
class VMDeviceDeleteArgs:
    id: int = Field(description="ID of the VM device to delete.")
    options: VMDeviceDeleteOptions = Field(
        default=VMDeviceDeleteOptions(),
        description="Options controlling the device deletion process.",
    )


@model
class VMDeviceDeleteResult:
    result: bool = Field(description="Whether the VM device was successfully deleted.")


@model
class VMDeviceDiskChoicesArgs:
    pass


@model
class VMDeviceDiskChoicesResult:
    result: dict[str, str] = Field(description="Available disk devices and storage volumes for VM attachment.")


@model
class VMDeviceIotypeChoicesArgs:
    pass


@model
class VMDeviceIotypeChoices:
    NATIVE: str = Field(default="NATIVE", description="Native asynchronous I/O for best performance with NVMe.")
    THREADS: str = Field(default="THREADS", description="Thread-based I/O suitable for most storage types.")
    IO_URING: str = Field(default="IO_URING", description="Linux io_uring interface for high-performance async I/O.")


@model
class VMDeviceIotypeChoicesResult:
    result: VMDeviceIotypeChoices = Field(description="IO-type choices for storage devices.")


@model
class VMDeviceNicAttachChoicesArgs:
    pass


@model
class VMDeviceNicAttachChoices:
    BRIDGE: list[str] = Field(description="Available bridge interfaces for NIC attachment.")
    MACVLAN: list[str] = Field(description="Available parent interfaces for creating MACVLAN NIC devices.")


@model
class VMDeviceNicAttachChoicesResult:
    result: VMDeviceNicAttachChoices = Field(description="Available NIC attach choices.")


@model
class VMDeviceBindChoicesArgs:
    pass


@model
class VMDeviceBindChoicesResult:
    result: dict[str, str] = Field(description="Available IP addresses for VM display server binding.")


@model
class VMDeviceIommuEnabledArgs:
    pass


@model
class VMDeviceIommuEnabledResult:
    result: bool = Field(description="Whether IOMMU (Input-Output Memory Management Unit) is enabled on the system.")


@model
class VMDevicePassthroughDeviceArgs:
    device: NonEmptyString = Field(description="PCI device identifier to get passthrough information for.")


@model
class VMDeviceCapability:
    class_: str | None = Field(api_name="class", description="PCI device class identifier. `null` if not available.")
    domain: str | None = Field(description="PCI domain number. `null` if not available.")
    bus: str | None = Field(description="PCI bus number. `null` if not available.")
    slot: str | None = Field(description="PCI slot number. `null` if not available.")
    function: str | None = Field(description="PCI function number. `null` if not available.")
    product: str | None = Field(description="Product name of the PCI device. `null` if not available.")
    vendor: str | None = Field(description="Vendor name of the PCI device. `null` if not available.")


@model
class VMDeviceIOMMUGroupAddress:
    domain: str = Field(description="PCI domain number for this IOMMU group address.")
    bus: str = Field(description="PCI bus number for this IOMMU group address.")
    slot: str = Field(description="PCI slot number for this IOMMU group address.")
    function: str = Field(description="PCI function number for this IOMMU group address.")


@model
class VMDeviceIOMMUGroup:
    number: int = Field(description="IOMMU group number for device isolation.")
    addresses: list[VMDeviceIOMMUGroupAddress] = Field(description="Array of PCI addresses in this IOMMU group.")


@model
class VMDevicePassthroughDevice:
    capability: VMDeviceCapability = Field(description="PCI device capability information.")
    controller_type: str | None = Field(
        description="Type of controller this device provides. `null` if not a controller.",
    )
    iommu_group: VMDeviceIOMMUGroup | None = Field(
        default=None,
        description="IOMMU group information for device isolation. `null` if IOMMU not available.",
    )
    available: bool = Field(description="Whether the device is available for passthrough to virtual machines.")
    drivers: list[str] = Field(description="Array of kernel drivers currently bound to this device.")
    error: Multiline[str] | None = Field(
        description="Error message if the device cannot be used for passthrough. `null` if no error.",
    )
    reset_mechanism_defined: bool = Field(
        description="Whether the device supports proper reset mechanisms for passthrough.",
    )
    description: Multiline[str] = Field(description="Human-readable description of the PCI device.")
    critical: bool = Field(description="Whether this device is critical to host system operation.")
    device_path: str | None = Field(description="Device filesystem path. `null` if not available.")


@model
class VMDevicePassthroughDeviceResult:
    result: VMDevicePassthroughDevice = Field(
        description="Detailed information about the specified PCI passthrough device.",
    )


type VMDevicePassthroughInfo = dict[str, VMDevicePassthroughDevice]


@model
class VMDevicePassthroughDeviceChoicesArgs:
    pass


@model
class VMDevicePassthroughDeviceChoicesResult:
    result: VMDevicePassthroughInfo = Field(
        description="Object of available PCI devices for passthrough with their detailed information.",
    )


@model
class USBCapability:
    product: str | None = Field(description="USB product name. `null` if not available.")
    product_id: str | None = Field(description="USB product identifier. `null` if not available.")
    vendor: str | None = Field(description="USB vendor name. `null` if not available.")
    vendor_id: str | None = Field(description="USB vendor identifier. `null` if not available.")
    bus: str | None = Field(description="USB bus number. `null` if not available.")
    device: str | None = Field(description="USB device number on bus. `null` if not available.")


@model
class VMDeviceUsbPassthroughDeviceArgs:
    device: NonEmptyString = Field(description="USB device identifier to get passthrough information for.")


@model
class USBPassthroughDevice:
    capability: USBCapability = Field(description="USB device capability and identification information.")
    available: bool = Field(description="Whether the USB device is available for passthrough to virtual machines.")
    error: Multiline[str] | None = Field(
        description="Error message if the device cannot be used for passthrough. `null` if no error.",
    )
    description: Multiline[str] = Field(description="Human-readable description of the USB device.")


type USBPassthroughInfo = dict[str, USBPassthroughDevice]


@model
class VMDeviceUsbPassthroughDeviceResult:
    result: USBPassthroughDevice = Field(description="Detailed information about the specified USB passthrough device.")


@model
class VMDeviceUsbPassthroughChoicesArgs:
    pass


@model
class VMDeviceUsbPassthroughChoicesResult:
    result: USBPassthroughInfo = Field(
        description="Object of available USB devices for passthrough with their detailed information.",
    )


@model
class VMDeviceUsbControllerChoicesArgs:
    pass


@model
class VMDeviceUsbControllerChoicesResult:
    result: dict[str, str] = Field(description="Available USB controller types for virtual machines.")


@model
class VMDeviceConvert:
    source: NonEmptyString = Field(description="Source path for the conversion (disk image file or ZFS volume).")
    destination: NonEmptyString = Field(
        description="Destination path for the conversion (disk image file or ZFS volume).",
    )


@model
class VMDeviceConvertArgs:
    vm_convert: VMDeviceConvert = Field(description="VM device conversion parameters.")


@model
class VMDeviceConvertResult:
    result: bool = Field(description="Whether the conversion operation was successful.")


@model
class VMDeviceVirtualSize:
    path: str = Field(description="Absolute path to the disk image.")


@model
class VMDeviceVirtualSizeArgs:
    vm_virtual_size: VMDeviceVirtualSize = Field(description="VM device virtual size parameters.")


@model
class VMDeviceVirtualSizeResult:
    result: int = Field(description="The virtual size of the disk image in bytes.")
