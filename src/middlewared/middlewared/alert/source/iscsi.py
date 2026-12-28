from collections import defaultdict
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
from middlewared.utils.iscsi.chap import chap_unusable, has_whitespace_or_control, invalid_characters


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
            'has a %(field)s containing the invalid character: %(char)r. CHAP may not work for iSCSI targets or '
            'discovery that use it, and the targets may be disabled. Change the %(field)s.'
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
        title='iSCSI Authorized Access has whitespace or a control character',
        text=(
            'The iSCSI Authorized Access with Group ID %(tag)d and %(userfield)s %(user)r '
            'has a %(field)s containing whitespace or a control character. CHAP may not work for iSCSI targets '
            'or discovery that use it, and the targets may be disabled. Change the %(field)s.'
        ),
    )

    field: str
    tag: int
    userfield: str
    user: str


@dataclass(kw_only=True)
class ISCSITargetCHAPUnusableAlert(AlertClass):
    config = AlertClassConfig(
        category=AlertCategory.SHARING,
        level=AlertLevel.ERROR,
        title='iSCSI Target Is Disabled Because Its CHAP Credentials Cannot Be Used',
        text=(
            'iSCSI access to target %(name)r is disabled because it requires CHAP and has no usable credentials in '
            'Authorized Access Group ID %(tags)s. Correct the credentials to restore access.'
        ),
    )

    name: str
    tags: str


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

        auths_by_tag: defaultdict[int, list[dict[str, Any]]] = defaultdict(list)
        for auth in await self.middleware.call('iscsi.auth.query'):
            auths_by_tag[auth['tag']].append(auth)
            for userfield, secretfield in (
                ('user', 'secret'),
                ('peeruser', 'peersecret')
            ):
                for field in (userfield, secretfield):
                    for char in invalid_characters(auth[field]):
                        alerts.append(
                            Alert(
                                ISCSIAuthSecretInvalidCharAlert(
                                    field=private_to_public[field],
                                    tag=auth['tag'],
                                    userfield=private_to_public[userfield],
                                    user=auth[userfield],
                                    char=char,
                                ),
                            )
                        )
                    if has_whitespace_or_control(auth[field]):
                        alerts.append(
                            Alert(
                                ISCSIAuthSecretWhitespaceAlert(
                                    field=private_to_public[field],
                                    tag=auth['tag'],
                                    userfield=private_to_public[userfield],
                                    user=auth[userfield],
                                ),
                            )
                        )

        if await self.middleware.call('iscsi.global.lio_enabled'):
            return alerts

        for target in await self.middleware.call('iscsi.target.query', [['mode', 'in', ['ISCSI', 'BOTH']]]):
            if chap_unusable(target['groups'], auths_by_tag):
                tags = sorted({group['auth'] for group in target['groups'] if group['authmethod'] != 'NONE'})
                alerts.append(
                    Alert(ISCSITargetCHAPUnusableAlert(name=target['name'], tags=', '.join(map(str, tags))))
                )

        return alerts
