from dataclasses import dataclass
from datetime import timedelta
import subprocess
from typing import Any

from middlewared.alert.base import Alert, AlertCategory, AlertClass, AlertClassConfig, AlertLevel, ThreadedAlertSource
from middlewared.alert.schedule import IntervalSchedule
from middlewared.alert.shared_context import SharedContext
from middlewared.utils.security import system_security_config_to_stig_type


# --------------- Monitored Alerts ----------------
@dataclass(kw_only=True)
class TrueNASVerifyServiceChangeDetectionAlert(AlertClass):
    config = AlertClassConfig(
        category=AlertCategory.AUDIT,
        level=AlertLevel.ERROR,
        title="TrueNAS Verify Service: Changes detected in root file system.",
        text=(
            "Root File System Verification reported %(verrs)s  Please see syslog for details regarding these files. '"
            "NOTE: Search syslog for messages from 'truenas_verify' and some descrepancies might be nominal."
        ),
    )

    verrs: str

    @classmethod
    def key_from_args(cls, args: Any) -> Any:
        return None


class TrueNASVerifyServiceChangeDetectionAlertSource(ThreadedAlertSource):
    """
    Periodic verification of root file system
    """
    schedule = IntervalSchedule(timedelta(hours=24))
    run_on_backup_node = False

    def check_sync(self, shared_context: SharedContext) -> list[Alert[Any]] | Alert[Any] | None:
        # Run only if in stig mode
        if self.stig_enabled():
            # Capture the results in syslog
            res = subprocess.run(['truenas_verify', 'syslog'], capture_output=True, text=True)
            if res.returncode:
                return Alert(
                    TrueNASVerifyServiceChangeDetectionAlert(verrs=res.stdout.strip()),
                )

        return None

    def stig_enabled(self) -> Any:
        security_config = self.middleware.call_sync2(self.middleware.services.system.security.config)
        enabled_stig = system_security_config_to_stig_type(security_config)
        return enabled_stig
