from __future__ import annotations

import typing

from truenas_pylicensed import LicenseError, verify
from truenas_pylicensed.features import LicenseFeature

from middlewared.plugins.update_.profile_ import UpdateProfiles
from middlewared.service_exception import CallError
from middlewared.utils.entitlements import EntitlementFacts, check_entitlement
from middlewared.utils.hardware import get_hardware_class
from middlewared.utils.license import get_license

if typing.TYPE_CHECKING:
    from middlewared.main import Middleware


def migrate(middleware: Middleware) -> None:
    """Move systems that may not use the Mission Critical update profile to General.

    A system with no saved profile used to be given the running release's, whether or not it could select it.
    """
    if middleware.call_sync2(middleware.services.update.config_safe).profile != UpdateProfiles.MISSION_CRITICAL.name:
        return

    status = verify()
    if status.code not in (LicenseError.OK, LicenseError.NO_LICENSE):
        # `truenas.entitlements.check` treats this as unlicensed, which would move a licensed system too.
        # Raising leaves the migration to run again after the next upgrade.
        raise CallError(f"Unable to determine whether this system is licensed: {status.error}")

    facts = EntitlementFacts(hardware_class=get_hardware_class(), license=get_license(status))
    if not check_entitlement(LicenseFeature.MISSION_CRITICAL, facts).entitled:
        middleware.call_sync2(middleware.services.update.set_profile, UpdateProfiles.GENERAL.name)
