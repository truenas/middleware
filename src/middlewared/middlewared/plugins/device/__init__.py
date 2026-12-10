from __future__ import annotations

from middlewared.api import api_method
from middlewared.api.base import BaseModel
from middlewared.api.current import (
    DeviceDisk,
    DeviceGetInfoArgs,
    DeviceGetInfoDisk,
    DeviceGetInfoOther,
    DeviceGetInfoResult,
    GPUInfo,
    SerialInfo,
)
from middlewared.service import Service, private
from middlewared.utils.serial import serial_port_choices

from . import disks as _disks
from . import gpus as _gpus
from . import udev as _udev

__all__ = ("DeviceService",)


class DeviceGetDisksArgs(BaseModel):
    get_partitions: bool = False


class DeviceGetDisksResult(BaseModel):
    result: dict[str, DeviceDisk]


class DeviceService(Service):
    class Config:
        cli_namespace = "system.device"
        generic = True

    @api_method(DeviceGetInfoArgs, DeviceGetInfoResult, roles=["READONLY_ADMIN"], check_annotations=True)
    async def get_info(
        self, data: DeviceGetInfoDisk | DeviceGetInfoOther
    ) -> dict[str, str] | dict[str, DeviceDisk] | list[SerialInfo] | list[GPUInfo]:
        """Get info for ``type`` device."""
        if isinstance(data, DeviceGetInfoDisk):
            if data.serials_only:
                return await self.call2(self.s.device.get_disk_serials)

            return await self.call2(self.s.device.get_disks, data.get_partitions)

        if data.type == "SERIAL":
            return await self.call2(self.s.device.get_serials)

        return await self.call2(self.s.device.get_gpus)

    @api_method(DeviceGetDisksArgs, DeviceGetDisksResult, private=True, check_annotations=True)
    def get_disks(self, get_partitions: bool = False) -> dict[str, DeviceDisk]:
        return _disks.get_disks(self.context, get_partitions)

    @private
    def get_disk_serials(self) -> dict[str, str]:
        return _disks.get_disk_serials(self.context)

    @private
    def get_disk(self, name: str, get_partitions: bool = False) -> DeviceDisk | None:
        return _disks.get_disk(self.context, name, get_partitions)

    @private
    def get_serials(self) -> list[SerialInfo]:
        return [SerialInfo.model_validate(serial) for serial in serial_port_choices()]

    @private
    def get_gpus(self) -> list[GPUInfo]:
        return _gpus.get_gpus(self.context)

    @private
    async def settle_udev_events(self) -> None:
        await _udev.settle_udev_events(self.context)

    @private
    async def trigger_udev_events(self, device: str) -> None:
        await _udev.trigger_udev_events(self.context, device)
