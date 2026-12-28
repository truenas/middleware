from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from middlewared.alert.base import (
    Alert,
    AlertCategory,
    AlertClass,
    AlertClassConfig,
    AlertLevel,
    AlertSource,
    NonDataclassAlertClass,
)
from middlewared.alert.schedule import IntervalSchedule
from middlewared.alert.shared_context import SharedContext
from middlewared.api.current import InterfaceIPInUseOptions
from middlewared.plugins.iscsi_.auth import INVALID_CHARACTERS


class ISCSIPortalIPAlert(NonDataclassAlertClass[str], AlertClass):
    config = AlertClassConfig(
        category=AlertCategory.SHARING,
        level=AlertLevel.WARNING,
        title='IP Addresses Bound to an iSCSI Portal Were Not Found',
        text='These IP addresses are bound to an iSCSI Portal but not found: %s.',
    )


class ISCSIPortalIPAlertSource(AlertSource):
    schedule = IntervalSchedule(timedelta(minutes=60))

    async def check(self, shared_context: SharedContext) -> Alert[ISCSIPortalIPAlert] | None:
        try:
            started = await self.call2(self.s.service.started, 'iscsitarget')
        except Exception:
            # during upgrade this crashed with a timeout error
            # so don't pollute the webUI with tracebacks
            return None
        else:
            if not started:
                return None

        in_use_ips = {
            i.address for i in await self.call2(self.s.interface.ip_in_use, InterfaceIPInUseOptions(any=True))
        }
        portals = {p['id']: p for p in await self.middleware.call('iscsi.portal.query')}
        ips: set[str] = set()
        for target in await self.middleware.call('iscsi.target.query'):
            for group in target['groups']:
                ips.update(
                    map(
                        lambda ip: ip['ip'],
                        filter(lambda a: a['ip'] not in in_use_ips, portals[group['portal']]['listen'])
                    )
                )

        if ips and await self.middleware.call('iscsi.global.alua_enabled'):
            # When ALUA is enabled on HA, the STANDBY node will report the
            # virtual IPs as missing.  Remove them if the corresponding
            # underlying IP is in use.
            choices = await self.middleware.call('iscsi.portal.listen_ip_choices')
            node = await self.middleware.call('failover.node')
            if node in ['A', 'B']:
                index = ['A', 'B'].index(node)
                vips = {k: v.split('/')[index] for k, v in choices.items() if v.find('/') != -1}
                ok = {ip for ip in ips if ip in vips and vips[ip] in in_use_ips}
                ips -= ok

        if ips:
            return Alert(ISCSIPortalIPAlert(', '.join(ips)))
        return None


@dataclass(kw_only=True)
class ISCSIAuthSecretInvalidCharAlert(AlertClass):
    config = AlertClassConfig(
        category=AlertCategory.SHARING,
        level=AlertLevel.WARNING,
        title='iSCSI Authorized Access has an invalid character',
        text=(
            'The iSCSI Authorized Access with Group ID %(tag)d and %(userfield)s %(user)r '
            'has a %(field)s containing the invalid character: %(char)r.'
        ),
    )

    field: str
    tag: int
    userfield: str
    user: str
    char: str


@dataclass(kw_only=True)
class ISCSIAuthSecretWhitespaceAlert(AlertClass):
    config = AlertClassConfig(
        category=AlertCategory.SHARING,
        level=AlertLevel.WARNING,
        title='iSCSI Authorized Access has leading or trailing whitespace',
        text=(
            'The iSCSI Authorized Access with Group ID %(tag)d and %(userfield)s %(user)r '
            'has a %(field)s containing leading or trailing whitespace.'
        ),
    )

    field: str
    tag: int
    userfield: str
    user: str


class ISCSIAuthSecretAlertSource(AlertSource):
    schedule = IntervalSchedule(timedelta(hours=24))
    run_on_backup_node = False

    async def check(self, shared_context: SharedContext) -> list[Alert[Any]]:
        alerts: list[Alert[Any]] = []

        private_to_public = {
            'user': 'User',
            'secret': 'Secret',
            'peeruser': 'Peer User',
            'peersecret': 'Peer Secret'
        }

        auths = await self.middleware.call('iscsi.auth.query')
        for auth in auths:
            for userfield, secretfield in (
                ('user', 'secret'),
                ('peeruser', 'peersecret')
            ):
                if auth[userfield] and auth[secretfield]:
                    for char in INVALID_CHARACTERS:
                        if char in auth[secretfield]:
                            alerts.append(
                                Alert(
                                    ISCSIAuthSecretInvalidCharAlert(
                                        field=private_to_public[secretfield],
                                        tag=auth['tag'],
                                        userfield=private_to_public[userfield],
                                        user=auth[userfield],
                                        char=char,
                                    ),
                                )
                            )
                    if auth[secretfield] != auth[secretfield].strip():
                        alerts.append(
                            Alert(
                                ISCSIAuthSecretWhitespaceAlert(
                                    field=private_to_public[secretfield],
                                    tag=auth['tag'],
                                    userfield=private_to_public[userfield],
                                    user=auth[userfield],
                                ),
                            )
                        )

        return alerts
