from __future__ import annotations

from truenas_pylibvirt.utils.usb import get_all_usb_devices

from middlewared.api.base import validate
from middlewared.api.current import ContainerDeviceNicAttachChoices, InterfaceChoicesOptions, USBPassthroughDevice
from middlewared.service import ServiceContext

from .bridge import BRIDGE_NAME


def nic_attach_choices(context: ServiceContext) -> ContainerDeviceNicAttachChoices:
    bridge: list[str] = [BRIDGE_NAME]
    macvlan: list[str] = []
    for inf in context.call_sync2(
        context.s.interface.choices, InterfaceChoicesOptions(exclude=['epair', 'tap', 'vnet'])
    ):
        if inf.startswith('br'):
            bridge.append(inf)
        else:
            macvlan.append(inf)
    return ContainerDeviceNicAttachChoices(BRIDGE=bridge, MACVLAN=macvlan)


def usb_choices() -> dict[str, USBPassthroughDevice]:
    return {
        key: validate(USBPassthroughDevice, value)
        for key, value in get_all_usb_devices().items()
    }


async def gpu_choices(context: ServiceContext) -> dict[str, str]:
    return {
        gpu.addr.pci_slot: gpu.vendor
        for gpu in await context.call2(context.s.device.get_gpus)
        if gpu.vendor in ('AMD', 'INTEL', 'NVIDIA') and gpu.available_to_host
    }
