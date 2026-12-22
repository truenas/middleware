from truenas_pyipmi import bmc

from middlewared.service import Service

from .utils import connect_bmc


class IpmiMcService(Service):

    class Config:
        namespace = 'ipmi.mc'
        private = True
        cli_namespace = 'service.ipmi.mc'

    def info(self):
        """Return looks like:
            {
                'auxiliary_firmware_revision_information': '06000000h',
                'bridge': 'unsupported',
                'chassis_device': 'supported',
                'device_available': 'yes (normal operation)',
                'device_id': '32',
                'device_revision': '1',
                'device_sdrs': 'unsupported',
                'firmware_revision': '6.71',
                'fru_inventory_device': 'supported',
                'ipmb_event_generator': 'supported',
                'ipmb_event_receiver': 'supported',
                'ipmi_version': '2.0',
                'manufacturer_id': '10876',
                'product_id': '2327',
                'sdr_repository_device': 'supported',
                'sel_device': 'supported',
                'sensor_device': 'supported'
            }
        """
        if not self.middleware.call_sync('ipmi.is_loaded'):
            return {}

        with connect_bmc() as fd:
            info = bmc.read_device(fd)

        support = {
            'sensor_device': bmc.DeviceSupport.SENSORS,
            'sdr_repository_device': bmc.DeviceSupport.SDR_REPOSITORY,
            'sel_device': bmc.DeviceSupport.SEL,
            'fru_inventory_device': bmc.DeviceSupport.FRU_INVENTORY,
            'ipmb_event_receiver': bmc.DeviceSupport.IPMB_EVENT_RECEIVER,
            'ipmb_event_generator': bmc.DeviceSupport.IPMB_EVENT_GENERATOR,
            'bridge': bmc.DeviceSupport.BRIDGE,
            'chassis_device': bmc.DeviceSupport.CHASSIS,
        }
        rv = {
            'device_id': str(info.device_id),
            'device_revision': str(info.device_revision),
            'device_sdrs': 'supported' if info.device_sdrs else 'unsupported',
            'firmware_revision': info.firmware_version,
            'device_available': 'yes (normal operation)' if info.available else 'no (update or initialization)',
            'ipmi_version': info.ipmi_version,
            'manufacturer_id': str(info.manufacturer_id),
            'product_id': str(info.product_id),
            **{k: 'supported' if v in info.support else 'unsupported' for k, v in support.items()},
        }
        if info.auxiliary_firmware is not None:
            rv['auxiliary_firmware_revision_information'] = f'{info.auxiliary_firmware.hex()}h'

        return rv
