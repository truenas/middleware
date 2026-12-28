from dataclasses import dataclass
import time
from typing import Any

from middlewared.alert.base import (
    Alert,
    AlertCategory,
    AlertClass,
    AlertClassConfig,
    AlertLevel,
    AlertSource,
    OneShotAlertClass,
)
from middlewared.alert.schedule import CrontabSchedule
from middlewared.alert.shared_context import SharedContext
from middlewared.service_exception import ValidationErrors
from middlewared.utils.filesystem.constants import FileType
from middlewared.utils.filesystem.directory import DirectoryRequestMask, directory_is_empty, iter_listdir
from middlewared.utils.smb import SMBSharePurpose

AUDIT_MAX_QUERY_ENTRIES = 1000
MAX_DIRECTORIES_LISTED = 10


def generate_alert_text(auth_log: list[dict[str, Any]]) -> list[str]:
    alert_text: dict[str, dict[str, Any]] = {}
    for x in auth_log:
        k = f'{x["clientAccount"] or x["becameAccount"]} - '
        k += x["workstation"] or x["address"]

        if k in alert_text:
            alert_text[k]['cnt'] += 1
            continue

        entry = {
            "client": k,
            "address": x["address"],
            "cnt": 1,
        }
        alert_text[k] = entry

    return [f"{entry['client']} at {entry['address']} ({entry['cnt']} times)" for entry in alert_text.values()]


@dataclass(kw_only=True)
class SMBLegacyProtocolAlert(AlertClass):
    config = AlertClassConfig(
        category=AlertCategory.SHARING,
        level=AlertLevel.NOTICE,
        title="SMB1 connections to TrueNAS server have been performed in last 24 hours",
        text="The following clients have established SMB1 sessions: %(err)s.",
    )

    err: str

    @classmethod
    def key_from_args(cls, args: Any) -> None:
        return None


@dataclass(kw_only=True)
class NTLMv1AuthenticationAlert(AlertClass):
    config = AlertClassConfig(
        category=AlertCategory.SHARING,
        level=AlertLevel.WARNING,
        title="NTLMv1 authentication has been attempted in the last 24 hours",
        text="The following clients have attempted NTLMv1 authentication: %(err)s",
    )

    err: str

    @classmethod
    def key_from_args(cls, args: Any) -> None:
        return None


@dataclass(kw_only=True)
class SMBPathAlert(AlertClass):
    config = AlertClassConfig(
        category=AlertCategory.SHARING,
        level=AlertLevel.CRITICAL,
        title="SMB share path has unresolvable issues",
        text="SMB shares have path-related configuration issues that may impact service stability: %(err)s",
    )

    err: str

    @classmethod
    def key_from_args(cls, args: Any) -> None:
        return None


@dataclass(kw_only=True)
class SMBPrivateDatasetsDirectoryAlert(AlertClass):
    config = AlertClassConfig(
        category=AlertCategory.SHARING,
        level=AlertLevel.WARNING,
        title="Private datasets SMB share has directories where user datasets belong",
        text=(
            "These directories in private datasets SMB shares are not datasets: %(dirs)s. SMB serves a directory "
            "with files at a user's path read-only, instead of creating the user's dataset. Move the files elsewhere "
            "and remove each directory. If one is the home directory of a local user, change the home directory to a "
            "path outside the share instead. TrueNAS then copies the contents to the new path. Once you are satisfied "
            "that the contents were copied correctly, you can remove the original directory manually."
        ),
    )

    dirs: str

    @classmethod
    def key_from_args(cls, args: Any) -> None:
        return None


def plain_directories(shares: list[dict[str, Any]]) -> list[str]:
    """Describe each directory with files directly in the path of one of `shares` that is not a mountpoint.

    Home directory validation did not cover private datasets shares. The documentation also led users to create home
    directories in them. Such a directory can take the place of the dataset that SMB creates for a user. SMB then
    serves it read-only. The alert puts admins on notice that they have to move this data to get to a supported
    configuration.

    The order matters. A home directory created after SMB created the user's dataset is that dataset or is inside it.
    That is safe. The dataset is a mountpoint, so it is not reported.

    The mountpoint of a dataset that is not mounted is an empty directory, so empty directories are left out.
    """
    found = []
    for share in shares:
        try:
            for entry in iter_listdir(share['path'], FileType.DIRECTORY, DirectoryRequestMask(0)):
                # .zfs is the snapshot directory, listed with snapdir=visible.
                if entry.name == '.zfs' or entry.is_mountpoint or directory_is_empty(entry.path):
                    continue

                found.append(f'{entry.path} (share "{share["name"]}")')
        except (OSError, RuntimeError):
            # The path of a disabled or locked share can be missing or not mounted.
            continue

    return sorted(found)


class SMBLegacyProtocolAlertSource(AlertSource):
    schedule = CrontabSchedule(hour=1)  # every 24 hours
    run_on_backup_node = False

    async def check(self, shared_context: SharedContext) -> Alert[Any] | None:
        if not await self.call2(self.s.service.started, 'cifs'):
            return None

        now = time.time()
        if not (auth_log := await self.middleware.call('audit.query', {
            'services': ['SMB'],
            'query-filters': [
                ['event', '=', 'AUTHENTICATION'],
                ['message_timestamp', '>', now - 86400],
                ['event_data.serviceDescription', '=', 'SMB']
            ],
            'query-options': {
                'select': ['event_data', 'address'],
                'limit': AUDIT_MAX_QUERY_ENTRIES,
            }
        })):
            return None

        parsed = []
        for entry in auth_log:
            parsed.append({
                'address': entry['address'],
                'clientAccount': entry['event_data'].get('clientAccount'),
                'becameAccount': entry['event_data'].get('becameAccount'),
                'workstation': entry['event_data'].get('workstation'),
            })

        return Alert(SMBLegacyProtocolAlert(
            err=', '.join(generate_alert_text(parsed)),
        ))


class NTLMv1AuthenticationAlertSource(AlertSource):
    schedule = CrontabSchedule(hour=0)  # every 24 hours
    run_on_backup_node = False

    async def check(self, shared_context: SharedContext) -> Alert[Any] | None:
        if not await self.call2(self.s.service.started, 'cifs'):
            return None

        smb_conf = await self.middleware.call('smb.config')
        if smb_conf['ntlmv1_auth']:
            return None

        now = time.time()
        if not (auth_log := await self.middleware.call('audit.query', {
            'services': ['SMB'],
            'query-filters': [
                ['event', '=', 'AUTHENTICATION'],
                ['message_timestamp', '>', now - 86400],
                ['event_data.serviceDescription', '=', 'SMB'],
                ['event_data.passwordType', '=', 'NTLMv1']
            ],
            'query-options': {
                'select': ['event_data', 'address'],
                'limit': AUDIT_MAX_QUERY_ENTRIES,
            }
        })):
            return None

        parsed = []
        for entry in auth_log:
            parsed.append({
                'address': entry['address'],
                'clientAccount': entry['event_data'].get('clientAccount'),
                'becameAccount': entry['event_data'].get('becameAccount'),
                'workstation': entry['event_data'].get('workstation'),
            })

        return Alert(NTLMv1AuthenticationAlert(
            err=', '.join(generate_alert_text(parsed)),
        ))


class SMBPathAlertSource(AlertSource):
    schedule = CrontabSchedule(hour=1)  # every 24 hours
    run_on_backup_node = False

    async def smb_path_alert_format(self, verrors: ValidationErrors) -> str:
        errors: list[str] = []
        for e in verrors:
            errors.append(f'{e[0].split(":")[0]}: {e[1]}')

        return ', '.join(errors)

    async def check(self, shared_context: SharedContext) -> Alert[Any] | None:
        verrors = ValidationErrors()

        for share in await self.middleware.call('sharing.smb.query', [['enabled', '=', True], ['locked', '=', False]]):
            try:
                await self.middleware.call(
                    'sharing.smb.validate_path_field',
                    share, f'{share["name"]}:', verrors
                )
            except Exception:
                self.middleware.logger.error('Failed to validate path field', exc_info=True)

        if not verrors:
            return None

        try:
            msg = await self.smb_path_alert_format(verrors)
        except Exception:
            self.middleware.logger.error('Failed to format error message', exc_info=True)
            return None

        return Alert(SMBPathAlert(err=msg))


class SMBPrivateDatasetsDirectoryAlertSource(AlertSource):
    schedule = CrontabSchedule(hour=1)  # every 24 hours
    run_on_backup_node = False

    async def check(self, shared_context: SharedContext) -> Alert[Any] | None:
        shares = await self.middleware.call(
            'sharing.smb.query', [['purpose', '=', SMBSharePurpose.PRIVATE_DATASETS_SHARE]]
        )
        if not shares:
            return None

        dirs = await self.middleware.run_in_thread(plain_directories, shares)
        if not dirs:
            return None

        listed = ', '.join(dirs[:MAX_DIRECTORIES_LISTED])
        if len(dirs) > MAX_DIRECTORIES_LISTED:
            listed += f', and {len(dirs) - MAX_DIRECTORIES_LISTED} more'

        return Alert(SMBPrivateDatasetsDirectoryAlert(dirs=listed))


@dataclass(kw_only=True)
class SMBUserMissingHashAlert(OneShotAlertClass):
    config = AlertClassConfig(
        category=AlertCategory.SHARING,
        level=AlertLevel.WARNING,
        title="SMB user is missing required password hash",
        text=(
            "One or more SMB users do not have a valid SMB password hash. This can happen if the TrueNAS configuration "
            "was restored without the secret seed. This can also happen if an SMB user was created with an empty "
            "password in an older version of TrueNAS. To correct this, do one of these steps: reset the user password "
            "in the TrueNAS UI or API, or disable SMB access for the user. Affected users: %(entries)s"
        ),
        keys=[],
    )

    entries: str
