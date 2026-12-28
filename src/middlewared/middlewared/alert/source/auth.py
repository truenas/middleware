from dataclasses import dataclass
from time import time
from typing import Any

from middlewared.alert.applicability import TRUENAS_HARDWARE
from middlewared.alert.base import Alert, AlertCategory, AlertClass, AlertClassConfig, AlertLevel, AlertSource
from middlewared.alert.schedule import CrontabSchedule
from middlewared.alert.shared_context import SharedContext
from middlewared.utils.audit import UNAUTHENTICATED

URL = "https://www.truenas.com/docs/scale/scaletutorials/credentials/adminroles/"
MAX_LOGINS_LISTED = 100


@dataclass(kw_only=True)
class AdminSessionAlert(AlertClass):
    config = AlertClassConfig(
        category=AlertCategory.SYSTEM,
        level=AlertLevel.WARNING,
        title="Administrator account activity",
        text=(
            "The root or default system administrator account was used to authenticate "
            "to the UI / API %(count)d times in the last 24 hours:</br>%(sessions)s.</br>"
            "To improve security, create one or more administrator accounts (see "
            f"<a href=\"{URL}\" target=\"_blank\">documentation</a>) "
            "with unique usernames and passwords and disable password access for default "
            "administrator accounts (<b>root</b>, <b>admin</b>, or <b>truenas_admin</b>)."
        ),
    )

    count: int
    sessions: str

    @classmethod
    def key_from_args(cls, args: Any) -> Any:
        return None


@dataclass(kw_only=True)
class APIFailedLoginAlert(AlertClass):
    config = AlertClassConfig(
        category=AlertCategory.SYSTEM,
        level=AlertLevel.WARNING,
        title="API Login Failures",
        text=(
            "%(count)d API login failures in the last 24 hours:\n%(sessions)s"
        ),
    )

    count: int
    sessions: str

    @classmethod
    def key_from_args(cls, args: Any) -> Any:
        return None


def audit_entry_to_msg(entry: dict[str, Any]) -> str:
    return (
        f'(username={entry["username"]},'
        f'session_id={entry["session"]},'
        f'address={entry["address"]})'
    )


class AdminSessionAlertSource(AlertSource):
    schedule = CrontabSchedule(hour=1)  # every 24 hours
    run_on_backup_node = True
    applies_to = TRUENAS_HARDWARE

    async def check(self, shared_context: SharedContext) -> Alert[AdminSessionAlert] | None:
        now = int(time())
        qf = [
            ['message_timestamp', '>', now - 86400],
            ['event', '=', 'AUTHENTICATION'],
            ['username', 'in', ['root', 'admin', 'truenas_admin']],
            ['success', '=', True]
        ]

        admin_login_count = await self.middleware.call('audit.query', {
            'services': ['MIDDLEWARE'],
            'query-filters': qf,
            'query-options': {'count': True}
        })
        if not admin_login_count:
            return None

        admin_logins = await self.middleware.call('audit.query', {
            'services': ['MIDDLEWARE'],
            'query-filters': qf,
            'query-options': {
                'select': [
                    'message_timestamp',
                    'event',
                    'session',
                    'username',
                    'address',
                    'success'
                ],
                'order_by': [
                    '-message_timestamp'
                ],
                'limit': MAX_LOGINS_LISTED
            }
        })

        audit_msg = ','.join([audit_entry_to_msg(entry) for entry in admin_logins])
        return Alert(
            AdminSessionAlert(count=admin_login_count, sessions=audit_msg)
        )


class APIFailedLoginAlertSource(AlertSource):
    schedule = CrontabSchedule(hour=1)  # every 24 hours
    run_on_backup_node = True

    async def check(self, shared_context: SharedContext) -> Alert[APIFailedLoginAlert] | None:
        now = int(time())
        qf = [
            ['message_timestamp', '>', now - 86400],
            ['event', '=', 'AUTHENTICATION'],
            ['username', '!=', UNAUTHENTICATED],
            ['success', '=', False]
        ]

        auth_failure_count = await self.middleware.call('audit.query', {
            'services': ['MIDDLEWARE'],
            'query-filters': qf,
            'query-options': {'count': True}
        })
        if not auth_failure_count:
            return None

        auth_failures = await self.middleware.call('audit.query', {
            'services': ['MIDDLEWARE'],
            'query-filters': qf,
            'query-options': {
                'select': [
                    'message_timestamp',
                    'event',
                    'session',
                    'username',
                    'address',
                    'success'
                ],
                'order_by': [
                    '-message_timestamp'
                ],
                'limit': MAX_LOGINS_LISTED
            }
        })
        if not auth_failures:
            return None

        audit_msg = ','.join([audit_entry_to_msg(entry) for entry in auth_failures])
        return Alert(
            APIFailedLoginAlert(count=auth_failure_count, sessions=audit_msg)
        )
