import os

from truenas_pyipmi.bmc import read_device
from truenas_pyipmi.sensors import read_sensors

from middlewared.api import api_method
from middlewared.api.current import IPMIIsLoadedArgs, IPMIIsLoadedResult
from middlewared.plugins.ipmi_.utils import BMCStatus, connect_bmc, overwrites_log, read_space
from middlewared.service import Service, private


class IPMIService(Service):
    class Config:
        cli_namespace = "system.ipmi"

    @api_method(IPMIIsLoadedArgs, IPMIIsLoadedResult, roles=["READONLY_ADMIN"])
    def is_loaded(self):
        """Returns a boolean value indicating if /dev/ipmi0 is loaded."""
        return os.path.exists("/dev/ipmi0")

    @private
    def status(self) -> BMCStatus | None:
        """Read everything that the alerts need with one connection. Return `None` if there is no BMC."""
        if not self.is_loaded():
            return None

        with connect_bmc() as fd:
            device = read_device(fd)
            info, allocation = read_space(fd)
            sensor_records, _ = self.middleware.call_sync("ipmi.sensors.records", fd)
            return BMCStatus(
                firmware_version=device.firmware_version,
                events=self.middleware.call_sync("ipmi.sel.events", fd),
                allocation=None if overwrites_log(fd, device.manufacturer_id, info) else allocation,
                # After the events, because a healthy sensor makes its older events obsolete
                readings=read_sensors(fd, sensor_records),
            )


async def setup(middleware):
    if await middleware.call("system.ready") and (await middleware.call("system.dmidecode_info"))["has-ipmi"]:
        # systemd generates a unit file that doesn't honor presets so when it's started on a system without a
        # BMC device, it always reports as a failure which is expected since no IPMI device exists. Instead
        # we check to see if dmidecode reports an ipmi device via type "38" of the SMBIOS spec. It's not
        # fool-proof but it's the best we got atm.
        await (await middleware.call2(middleware.services.service.control, "START", "openipmi")).wait(raise_error=True)
