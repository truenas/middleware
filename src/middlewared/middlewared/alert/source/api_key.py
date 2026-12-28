from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from middlewared.alert.base import Alert, AlertCategory, AlertClass, AlertClassConfig, AlertLevel, AlertSource
from middlewared.alert.schedule import IntervalSchedule
from middlewared.alert.shared_context import SharedContext


@dataclass(kw_only=True)
class ApiKeyRevokedAlert(AlertClass):
    config = AlertClassConfig(
        category=AlertCategory.SYSTEM,
        level=AlertLevel.WARNING,
        title="API Key Revoked",
        text=(
            "%(name)s: API key has been revoked and must either be renewed or deleted. "
            "Revoke reason: %(reason)s. "
            "Once the maintenance is complete, API client configuration must be updated to "
            "use the renewed API key."
        ),
    )

    name: str
    reason: str


class ApiKeyRevokedAlertSource(AlertSource):
    schedule = IntervalSchedule(timedelta(hours=1))
    run_on_backup_node = False

    async def check(self, shared_context: SharedContext) -> list[Alert[Any]] | Alert[Any] | None:
        alerts: list[Alert[Any]] = []
        for key in await self.call2(self.s.api_key.query):
            if key.revoked:
                alerts.append(Alert(ApiKeyRevokedAlert(
                    name=key.name,
                    reason=key.revoked_reason or '',
                )))

        return alerts
