from types import MappingProxyType

from truenas_pyipmi import bmc

from middlewared.api import api_method
from middlewared.api.current import (
    IpmiChassisIdentifyArgs,
    IpmiChassisIdentifyResult,
    IpmiChassisInfoArgs,
    IpmiChassisInfoResult,
)
from middlewared.service import Service, ValidationError, private

from .utils import connect_bmc

RESTORE_POLICIES = MappingProxyType({
    bmc.RestorePolicy.STAY_OFF: 'Always off',
    bmc.RestorePolicy.PREVIOUS_STATE: 'Restore',
    bmc.RestorePolicy.POWER_ON: 'Always on',
    bmc.RestorePolicy.UNKNOWN: 'unknown',
})
# The BMC can report more than one of these and the first one is used
POWER_EVENTS = MappingProxyType({
    bmc.PowerEvent.AC_FAILED: 'ac failed',
    bmc.PowerEvent.OVERLOAD: 'power down due to power overload',
    bmc.PowerEvent.INTERLOCK: 'power down due to activation of interlock switch',
    bmc.PowerEvent.POWER_FAULT: 'power down due to power fault',
    bmc.PowerEvent.ON_BY_IPMI: 'power on via ipmi command',
})
IDENTIFY_STATES = MappingProxyType({
    # The webUI compares this value
    bmc.IdentifyState.OFF: 'off',
    bmc.IdentifyState.TIMED: 'Timed on',
    bmc.IdentifyState.ON: 'Indefinite on',
})


def format_chassis(status: bmc.ChassisStatus) -> dict[str, str]:
    def fault(value: bool) -> str:
        return 'true' if value else 'false'

    def active(value: bool) -> str:
        return 'active' if value else 'inactive'

    rv = {
        'system_power': 'on' if status.power_on else 'off',
        'power_overload': fault(status.power_overload),
        'interlock': active(status.interlock),
        'power_fault': fault(status.power_fault),
        'power_control_fault': fault(status.power_control_fault),
        'power_restore_policy': RESTORE_POLICIES[status.restore_policy],
        'last_power_event': next((v for k, v in POWER_EVENTS.items() if k in status.last_power_event), 'unknown'),
        'chassis_intrusion': active(status.intrusion),
        'front_panel_lockout': active(status.front_panel_lockout),
        'drive_fault': fault(status.drive_fault),
        'cooling/fan_fault': fault(status.fan_fault),
    }
    if status.identify is not None:
        rv['chassis_identify_state'] = IDENTIFY_STATES[status.identify]
    if status.buttons is not None:
        for button in ('power_off', 'reset', 'diagnostic_interrupt', 'standby'):
            disabled = getattr(status.buttons, f'{button}_disabled')
            allowed = getattr(status.buttons, f'{button}_disable_allowed')
            rv[f'{button}_button'] = 'disabled' if disabled else 'enabled'
            rv[f'{button}_button_disable'] = 'allowed' if allowed else 'unallowed'

    return rv


class IpmiChassisService(Service):

    class Config:
        namespace = 'ipmi.chassis'
        cli_namespace = 'service.ipmi.chassis'

    @private
    def info_impl(self):
        """Implementation method to get IPMI chassis info from local system."""
        if not self.middleware.call_sync('ipmi.is_loaded'):
            return {}

        with connect_bmc() as fd:
            return format_chassis(bmc.read_chassis(fd))

    @api_method(
        IpmiChassisInfoArgs,
        IpmiChassisInfoResult,
        roles=['IPMI_READ'],
    )
    def info(self, data):
        """
        Return IPMI chassis info.

        On an HA system, set ``query-remote`` to ``true`` to return the chassis info from the
        remote controller instead of the local one.
        """
        query_remote = data.get('query-remote', False)
        result = {}
        if not query_remote:
            result = self.info_impl()
        elif self.middleware.call_sync('failover.licensed'):
            try:
                # Call public method 'info' on remote without parameters
                # This executes locally on the remote node (query_remote defaults to False)
                result = self.middleware.call_sync(
                    'failover.call_remote', 'ipmi.chassis.info'
                )
            except Exception:
                result = {}

        return result

    @private
    def identify_impl(self, verb):
        """Implementation method to set IPMI chassis identify state on local system."""
        if self.middleware.call_sync('ipmi.is_loaded'):
            with connect_bmc() as fd:
                bmc.set_identify(fd, verb == 'ON')

    @api_method(
        IpmiChassisIdentifyArgs,
        IpmiChassisIdentifyResult,
        roles=['IPMI_WRITE'],
    )
    def identify(self, data):
        """
        Toggle the chassis identify light on or off.

        On an HA system, set ``apply_remote`` to ``true`` to apply the change to the remote
        controller instead of the local one.
        """
        verb = data.get('verb', 'ON')
        apply_remote = data.get('apply_remote', False)

        if not apply_remote:
            self.identify_impl(verb)
        elif self.middleware.call_sync('failover.licensed'):
            try:
                # Call public method 'identify' on remote without parameters
                # This executes locally on the remote node (apply_remote defaults to False)
                self.middleware.call_sync(
                    'failover.call_remote', 'ipmi.chassis.identify', [{'verb': verb}]
                )
            except Exception as e:
                raise ValidationError(
                    'ipmi.chassis.identify',
                    f'Failed to apply chassis identify on remote controller: {e}'
                )
