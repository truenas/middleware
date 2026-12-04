from dataclasses import dataclass
from datetime import timedelta
import errno
from typing import Any

from middlewared.alert.base import Alert, AlertCategory, AlertClass, AlertClassConfig, AlertLevel, AlertSource
from middlewared.alert.schedule import IntervalSchedule
from middlewared.alert.shared_context import SharedContext
from middlewared.service_exception import CallError
from middlewared.utils.directoryservices.constants import DSStatus, DSType
from middlewared.utils.directoryservices.health import (
    ADHealthError,
    DSHealthObj,
    IPAHealthError,
    KRB5HealthError,
    LDAPHealthError,
)


@dataclass(kw_only=True)
class DirectoryServiceBindAlert(AlertClass):
    config = AlertClassConfig(
        category=AlertCategory.DIRECTORY_SERVICE,
        level=AlertLevel.WARNING,
        title="DirectoryService Bind Is Not Healthy",
        text="%(err)s.",
    )

    err: str

    @classmethod
    def key_from_args(cls, args: Any) -> None:
        return None


@dataclass(kw_only=True)
class DirectoryServiceDnsUpdateAlert(AlertClass):
    config = AlertClassConfig(
        category=AlertCategory.DIRECTORY_SERVICE,
        level=AlertLevel.WARNING,
        title="DirectoryService DNS Update Failed",
        text="%(err)s.",
    )

    err: str

    @classmethod
    def key_from_args(cls, args: Any) -> None:
        return None


class DirectoryServiceDomainBindAlertSource(AlertSource):
    schedule = IntervalSchedule(timedelta(minutes=10))
    run_on_backup_node = False

    async def check(self, shared_context: SharedContext) -> Alert[Any] | None:
        if DSHealthObj.dstype is None:
            return None

        if DSHealthObj.status in (DSStatus.JOINING, DSStatus.LEAVING):
            # Some op is in progress, don't interfere
            return None

        try:
            await self.middleware.call('directoryservices.health.check')
        except (KRB5HealthError, ADHealthError, LDAPHealthError, IPAHealthError):
            # this is potentially recoverable
            try:
                await self.middleware.call('directoryservices.health.recover')
            except Exception as e:
                # Recovery failed, generate an alert
                return Alert(DirectoryServiceBindAlert(err=str(e)))

        except Exception:
            # We shouldn't be raising other sorts of errors
            self.middleware.logger.error("Unexpected error while performing health check.", exc_info=True)

        if DSHealthObj.dstype is DSType.IPA and DSHealthObj.status is DSStatus.HEALTHY:
            try:
                await self.middleware.call('directoryservices.connection.ipa_smb_heal_machine_account')
            except Exception as e:
                return Alert(DirectoryServiceBindAlert(err=(
                    'Failed to check or regenerate the IPA SMB machine account credentials. SMB '
                    'authentication against the IPA domain may not work until this is '
                    f'resolved: {e}'
                )))

        return None


class DirectoryServiceDnsUpdateAlertSource(AlertSource):
    # The DNS updates are potentially going to happen every 7 days, but we check whether it's
    # needed more frequently. The reason for this is that users get a bit antsy if there's a
    # long-lived alert. The actual test itself (directoryservices.connection.refresh_dns) is not
    # expensive (a few datastore queries and reading a state file) and so once-per-hour isn't
    # going to generate excessive load.
    schedule = IntervalSchedule(timedelta(hours=1))
    run_on_backup_node = False

    async def check(self, shared_context: SharedContext) -> Alert[Any] | None:
        if DSHealthObj.dstype is None:
            return None

        try:
            # checks for enabled DS and whether DNS updates are enabled occur in this method
            await self.middleware.call('directoryservices.connection.renew_dns')
        except RuntimeError as exc:
            # This most likely means somehow someone has cleared the kerberos realm without
            # disabling directory services. Most likely scenario is playing around with datastore
            # plugin or sqlite3 commands.
            self.middleware.logger.warning('Periodic DNS update failed due to misconfiguration.', exc_info=True)
            return Alert(DirectoryServiceDnsUpdateAlert(err=str(exc)))
        except FileNotFoundError:
            # This happens if the system dataset is not mounted. We'll log an error but not
            # raise an alert because there are probably many other things hollering about the
            # broken sytsem dataset.
            self.middleware.logger.warning('Periodic DNS update failed due to broken system dataset.', exc_info=True)
        except CallError as exc:
            self.middleware.logger.warning('Periodic DNS update failed.', exc_info=True)

            if exc.errno == errno.ENOKEY:
                # No kerberos ticket
                errmsg = (
                    'Unable to perform DNS update because no kerberos ticket is available. '
                    'See the DirectoryServiceBindAlert for more information. This alert will clear itself during the '
                    'next check after directory services are healthy again.'
                )
            else:
                errmsg = exc.errmsg

            return Alert(DirectoryServiceDnsUpdateAlert(err=errmsg))
        except Exception as exc:
            # If needed we can enhance this in the future to parse CallError
            self.middleware.logger.warning('Periodic DNS update failed.', exc_info=True)
            return Alert(DirectoryServiceDnsUpdateAlert(err=str(exc)))

        return None
