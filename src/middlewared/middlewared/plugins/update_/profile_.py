from __future__ import annotations

import asyncio
import enum
import typing

from truenas_pylicensed.features import LicenseFeature

from middlewared.api.current import UpdateProfileChoice
from middlewared.service import ServiceContext
from middlewared.service_exception import CallError
from .trains import get_manifest_file, get_train_releases, get_trains

if typing.TYPE_CHECKING:
    from middlewared.main import Middleware

DEVELOPER_BUILD_MARKERS = ('CUSTOM', 'INTERNAL', 'MASTER')


class UpdateProfiles(enum.IntEnum):
    DEVELOPER = 0
    EARLY_ADOPTER = 1
    GENERAL = 2
    MISSION_CRITICAL = 3

    @property
    def display_name(self) -> str:
        return self.describe(False, True).name

    def describe(self, mission_critical_entitled: bool, available: bool) -> UpdateProfileChoice:
        return {
            UpdateProfiles.DEVELOPER: UpdateProfileChoice(
                name='Developer',
                footnote='',
                description=(
                    'Developer software with new features and bugs alike. '
                    'Allows users to contribute directly to the development process.'
                ),
                available=available,
            ),
            UpdateProfiles.EARLY_ADOPTER: UpdateProfileChoice(
                name='Early Adopter',
                footnote='',
                description=(
                    'Pre-release access to new features and functionality of '
                    'TrueNAS software. Some issues may need workarounds, bug '
                    'reports or patience.'
                ),
                available=available,
            ),
            UpdateProfiles.GENERAL: UpdateProfileChoice(
                name='General',
                footnote='(not recommended)' if mission_critical_entitled else '(Default)',
                description=(
                    'Field tested software with mature features. Few issues are expected.'
                ),
                available=available,
            ),
            UpdateProfiles.MISSION_CRITICAL: UpdateProfileChoice(
                name='Mission Critical',
                footnote='',
                description=(
                    'Mature software that enables 24×7 operations with high availability '
                    'for a very clearly defined use case. Software updates are very '
                    'infrequent and based on need.'
                ),
                available=available,
            )
        }.get(self, UpdateProfileChoice(name='', footnote='', description='', available=available))


async def profile_choices(context: ServiceContext) -> dict[str, UpdateProfileChoice]:
    profiles = {}
    config = await context.call2(context.s.update.config_safe)
    mission_critical_entitled = (
        await context.call2(context.s.truenas.entitlements.check, LicenseFeature.MISSION_CRITICAL)
    ).entitled
    current_profile = UpdateProfiles[await current_version_profile(context)]
    for profile in UpdateProfiles:
        available = profile.name == config.profile or profile <= current_profile
        info = profile.describe(mission_critical_entitled, available)
        if mission_critical_entitled:
            if profile >= UpdateProfiles.GENERAL:
                profiles[profile.name] = info
        else:
            if profile <= UpdateProfiles.GENERAL:
                profiles[profile.name] = info
    return profiles


async def profile_matches(context: ServiceContext, name: str, selected_name: str) -> bool:
    return UpdateProfiles[name] >= UpdateProfiles[selected_name]


async def current_version_profile(context: ServiceContext) -> str:
    manifest = get_manifest_file()
    current_train_releases = await get_train_releases(context, manifest.train)
    current_version = await context.middleware.call('system.version_short')
    if (current_release := current_train_releases.get(current_version)) is None:
        if any(substring in current_version for substring in DEVELOPER_BUILD_MARKERS):
            return 'DEVELOPER'

        raise CallError(
            f'Current software version ({current_version}) is not present in the update train releases file'
        )

    return current_release.profile


async def default_profile(context: ServiceContext) -> str:
    """The profile to save on a system that has none: the running release's, limited to those it may use."""
    release_profile = UpdateProfiles[await current_version_profile(context)]
    entitlement = await context.call2(context.s.truenas.entitlements.check, LicenseFeature.MISSION_CRITICAL)
    if not entitlement.entitled:
        return min(release_profile, UpdateProfiles.GENERAL).name

    if release_profile is UpdateProfiles.DEVELOPER:
        # Nightly and internal builds never match a higher profile.
        return release_profile.name

    return max(release_profile, UpdateProfiles.GENERAL).name


async def release_profile(context: ServiceContext, version: str) -> str | None:
    """The profile of `version` on the update server, or `None` if no train lists it.

    An update file's manifest does not name its train, so every train's release file is searched. An unlisted
    development build counts as `DEVELOPER`, as it does in `current_version_profile`.
    """
    trains = await get_trains(context)
    results = await asyncio.gather(
        *[get_train_releases(context, name) for name in trains.trains], return_exceptions=True,
    )
    for releases in results:
        if isinstance(releases, BaseException):
            continue

        if (release := releases.get(version)) is not None:
            return release.profile

    if any(substring in version for substring in DEVELOPER_BUILD_MARKERS):
        return UpdateProfiles.DEVELOPER.name

    return None


async def manual_update_warning(context: ServiceContext, version: str) -> str | None:
    """A warning when `version` is less conservative than the configured profile, otherwise `None`.

    `None` is also returned when either profile cannot be determined, for example without access to the update
    server, so that a manual update is never blocked by the check itself.
    """
    try:
        selected = UpdateProfiles[(await context.call2(context.s.update.config)).profile]
        rating = await release_profile(context, version)
        release = None if rating is None else UpdateProfiles[rating]
    except Exception:
        context.logger.debug('Unable to compare the profile of %r with the configured profile', version, exc_info=True)
        return None

    if release is None:
        context.logger.debug('Update server does not list %r, so its profile is unknown', version)
        return None

    if release >= selected:
        return None

    warning = (
        f'TrueNAS {version} is rated {release.display_name}, but the update profile of this system is '
        f'{selected.display_name}. The update profile stays {selected.display_name}, so no updates are offered until '
        f'a release newer than {version} is rated {selected.display_name} or above.'
    )
    if release is UpdateProfiles.DEVELOPER:
        warning += ' Developer builds are not intended for systems that store critical data.'

    return warning


async def post_license_update(
    middleware: Middleware,
    had_license: bool,
    *args: typing.Any,
    **kwargs: typing.Any,
) -> None:
    # Only the unlicensed -> licensed transition force-sets the profile, so `had_license` is
    # checked first and an already-licensed system never queries the entitlement. Removing a
    # license deliberately does not move the profile back down.
    if not had_license and (
        await middleware.call2(middleware.services.truenas.entitlements.check, LicenseFeature.MISSION_CRITICAL)
    ).entitled:
        await middleware.call2(middleware.services.update.set_profile, UpdateProfiles.MISSION_CRITICAL.name)


async def setup(middleware: Middleware) -> None:
    middleware.register_hook('system.post_license_update', post_license_update)
