from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from middlewared.alert.applicability import EXPECTED_TO_BE_LICENSED
from middlewared.alert.base import (
    Alert,
    AlertCategory,
    AlertClass,
    AlertClassConfig,
    AlertLevel,
    AlertSource,
)
from middlewared.alert.schedule import IntervalSchedule
from middlewared.alert.shared_context import SharedContext


@dataclass(kw_only=True)
class FIPSMisconfigurationAlert(AlertClass):
    config = AlertClassConfig(
        category=AlertCategory.SECURITY,
        level=AlertLevel.CRITICAL,
        title="FIPS misconfiguration",
        text="FIPS is %(configuration)s, but FIPS provider is %(state)s.",
    )

    configuration: str
    state: str


class FIPSProviderAlertSource(AlertSource):
    schedule = IntervalSchedule(timedelta(hours=1))

    applies_to = EXPECTED_TO_BE_LICENSED
    run_on_backup_node = False

    async def check(self, shared_context: SharedContext) -> list[Alert[Any]] | Alert[Any] | None:
        fips_configured = (await self.middleware.call2(self.middleware.services.system.security.config)).enable_fips
        configuration = "enabled" if fips_configured else "disabled"

        try:
            fips_enabled = await self.middleware.call2(self.middleware.services.system.security.info.fips_enabled)
        except Exception:
            return Alert(FIPSMisconfigurationAlert(configuration=configuration, state="unknown"))

        if fips_configured and not fips_enabled:
            return Alert(FIPSMisconfigurationAlert(configuration=configuration, state="not active"))

        if not fips_configured and fips_enabled:
            return Alert(FIPSMisconfigurationAlert(configuration=configuration, state="active"))

        return None
