from ipaddress import IPv4Address

from truenas_pyipmi import lan
from truenas_pyipmi.errors import IpmiError

from middlewared.api import api_method
from middlewared.api.current import (
    IPMILanChannelsArgs,
    IPMILanChannelsResult,
    IPMILanEntry,
    IPMILanQueryArgs,
    IPMILanQueryResult,
    IPMILanUpdateArgs,
    IPMILanUpdateResult,
)
from middlewared.service import (
    Service,
    ValidationError,
    ValidationErrors,
    private,
)
from middlewared.utils.filter_list import filter_list

from .utils import connect_bmc

# `ipmi.lan.update` only manages this user
BMC_USER_ID = 2
# A change of the VLAN restarts the network of the BMC and the library waits for it
UPDATE_TIMEOUT = 180


def format_config(channel: int, config: lan.LanConfig) -> dict:
    sources = {
        lan.IpSource.UNSPECIFIED: 'unspecified',
        lan.IpSource.STATIC: 'static',
        # The webUI compares this value
        lan.IpSource.DHCP: 'use_dhcp',
        lan.IpSource.BIOS: 'use_bios',
        lan.IpSource.OTHER: 'use_others',
    }
    rv = {
        'channel': channel,
        'id': channel,
        'ip_address_source': sources[config.ip_source or lan.IpSource.UNSPECIFIED],
        'ip_address': str(config.ip_address),
        'mac_address': config.mac_address,
        'subnet_mask': str(config.subnet_mask),
        'vlan_id': config.vlan_id if config.vlan_enabled else None,
        'vlan_id_enable': bool(config.vlan_enabled),
    }
    # A BMC does not have to report these
    optional = {
        'default_gateway_ip_address': config.default_gateway,
        'default_gateway_mac_address': config.default_gateway_mac,
        'backup_gateway_ip_address': config.backup_gateway,
        'backup_gateway_mac_address': config.backup_gateway_mac,
    }
    rv.update({k: str(v) for k, v in optional.items() if v is not None})
    if config.vlan_priority is not None:
        rv['vlan_priority'] = config.vlan_priority

    return rv


def apply_config(channel, data, logger):
    address = None
    if not data['dhcp']:
        address = lan.StaticAddress(
            ip_address=IPv4Address(data['ipaddress']),
            subnet_mask=IPv4Address(data['netmask']),
            gateway=IPv4Address(data['gateway']),
        )

    with connect_bmc() as fd:
        lan.write_config(fd, channel, address, data['vlan'])
        for change in (lan.enable_access, lan.write_auth_types, lan.enable_arp):
            try:
                change(fd, channel)
            except IpmiError as e:
                # Not every BMC lets us change these and the address works without them
                logger.warning('IPMI channel %r: %s failed: %s', channel, change.__name__, e)

        if data['password']:
            lan.set_password(fd, BMC_USER_ID, data['password'])
        lan.enable_user(fd, BMC_USER_ID)


class IPMILanService(Service):

    class Config:
        namespace = 'ipmi.lan'
        cli_namespace = 'network.ipmi'
        role_prefix = 'IPMI'
        entry = IPMILanEntry

    @api_method(
        IPMILanChannelsArgs,
        IPMILanChannelsResult,
        roles=['IPMI_READ'],
    )
    def channels(self):
        """Return a list of available IPMI channels."""
        if not self.middleware.call_sync('ipmi.is_loaded'):
            return []

        with connect_bmc() as fd:
            channels = list(lan.read_channels(fd))

        if self.middleware.call_sync('truenas.get_chassis_hardware').startswith('TRUENAS-F'):
            # We cannot expose IPMI lan channel 8 on the f-series platform
            channels = [i for i in channels if i != 8]

        return channels

    @private
    def query_impl(self):
        if not (channels := self.channels()):
            return []

        with connect_bmc() as fd:
            return [format_config(channel, lan.read_config(fd, channel)) for channel in channels]

    @api_method(
        IPMILanQueryArgs,
        IPMILanQueryResult,
        roles=['IPMI_READ'],
    )
    def query(self, data):
        """Query available IPMI Channels with ``query-filters`` and ``query-options``."""
        result = []
        if not data['ipmi-options']['query-remote']:
            result = self.query_impl()
        elif self.middleware.call_sync('failover.licensed'):
            try:
                result = self.middleware.call_sync(
                    'failover.call_remote', 'ipmi.lan.query_impl'
                )
            except Exception:
                # could be ENOMETHOD on upgrade or could be that
                # remote node isn't connected/functioning etc OR
                # could be that we're not on an HA system. In
                # either of the scenarios, we just need to return
                # an empty list
                result = []

        return filter_list(result, data['query-filters'], data['query-options'])

    @api_method(
        IPMILanUpdateArgs,
        IPMILanUpdateResult,
        roles=['IPMI_WRITE'],
        audit='Update IPMI configuration'
    )
    def update(self, id_, data):
        """Update IPMI channel configuration."""
        verrors = ValidationErrors()
        schema = 'ipmi.lan.update'
        if not self.middleware.call_sync('ipmi.is_loaded'):
            verrors.add(schema, '/dev/ipmi0 could not be found')
        elif id_ not in self.channels():
            verrors.add(schema, f'IPMI channel number {id_!r} not found')
        verrors.check()

        # It's _very_ important to pop this key so that
        # we don't have a situation where we send the same
        # data across to the other side which turns around
        # and sends it back to us causing a loop
        apply_remote = data.pop('apply_remote')
        if not apply_remote:
            apply_config(id_, data, self.logger)
            return id_
        elif self.middleware.call_sync('failover.licensed'):
            try:
                return self.middleware.call_sync(
                    'failover.call_remote', 'ipmi.lan.update', [id_, data], {'timeout': UPDATE_TIMEOUT}
                )
            except Exception as e:
                raise ValidationError(schema, f'Failed to apply IPMI config on remote controller: {e}')
