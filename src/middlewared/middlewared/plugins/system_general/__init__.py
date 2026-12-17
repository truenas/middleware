from __future__ import annotations

from typing import TYPE_CHECKING

from middlewared.api import api_method
from middlewared.api.current import (
    SystemGeneralCheckinArgs,
    SystemGeneralCheckinResult,
    SystemGeneralCheckinWaitingArgs,
    SystemGeneralCheckinWaitingResult,
    SystemGeneralCountryChoicesArgs,
    SystemGeneralCountryChoicesResult,
    SystemGeneralEntry,
    SystemGeneralKbdmapChoicesArgs,
    SystemGeneralKbdmapChoicesResult,
    SystemGeneralLocalUrlArgs,
    SystemGeneralLocalUrlResult,
    SystemGeneralTimezoneChoicesArgs,
    SystemGeneralTimezoneChoicesResult,
    SystemGeneralUiAddressChoicesArgs,
    SystemGeneralUiAddressChoicesResult,
    SystemGeneralUiCertificateChoicesArgs,
    SystemGeneralUiCertificateChoicesResult,
    SystemGeneralUiHttpsprotocolsChoicesArgs,
    SystemGeneralUiHttpsprotocolsChoicesResult,
    SystemGeneralUiRestartArgs,
    SystemGeneralUiRestartResult,
    SystemGeneralUiV6addressChoicesArgs,
    SystemGeneralUiV6addressChoicesResult,
    SystemGeneralUpdate,
    SystemGeneralUpdateArgs,
    SystemGeneralUpdateResult,
)
from middlewared.service import GenericConfigService, private
from middlewared.utils.country_codes import get_country_codes
from middlewared.utils.kbdmap_choices import kbdmap_choices

from . import keymap as _keymap
from . import timezone as _timezone
from . import ui as _ui
from .config import SystemGeneralConfigServicePart

if TYPE_CHECKING:
    from middlewared.main import Middleware

__all__ = ("SystemGeneralService",)


class SystemGeneralService(GenericConfigService[SystemGeneralEntry]):
    class Config:
        namespace = "system.general"
        cli_namespace = "system.general"
        role_prefix = "SYSTEM_GENERAL"
        entry = SystemGeneralEntry
        generic = True

    def __init__(self, middleware: Middleware) -> None:
        super().__init__(middleware)
        self._svc_part = SystemGeneralConfigServicePart(self.context)

    @api_method(
        SystemGeneralUpdateArgs, SystemGeneralUpdateResult, audit="System general update", check_annotations=True
    )
    async def do_update(self, data: SystemGeneralUpdate) -> SystemGeneralEntry:
        """
        Update System General Service Configuration.

        UI configuration is not applied automatically. Call :method:`system.general.ui_restart` to apply new UI
        settings (all HTTP connections will be aborted) or specify ``ui_restart_delay`` (in seconds) to automatically
        apply them after some small amount of time necessary you might need to receive the response for your settings
        update request.

        If incorrect UI configuration is applied, you might loss API connectivity and won't be able to fix the settings.
        To avoid that, specify ``rollback_timeout`` (in seconds). It will automatically roll back UI configuration
        to the previously working settings after ``rollback_timeout`` passes unless you call
        :method:`system.general.checkin` in case the new settings were correct and no rollback is necessary.
        """
        return await self._svc_part.do_update(data)

    @api_method(
        SystemGeneralCheckinWaitingArgs,
        SystemGeneralCheckinWaitingResult,
        roles=["SYSTEM_GENERAL_WRITE"],
        check_annotations=True,
    )
    async def checkin_waiting(self) -> int | None:
        """
        Determines whether we are waiting user to check in the applied UI settings changes before they are rolled
        back. Returns a number of seconds before the automatic rollback or null if there are no changes pending.
        """
        return self._svc_part.checkin_waiting()

    @api_method(
        SystemGeneralCheckinArgs, SystemGeneralCheckinResult, roles=["SYSTEM_GENERAL_WRITE"], check_annotations=True
    )
    async def checkin(self) -> None:
        """
        After UI settings are saved with ``rollback_timeout`` this method needs to be called within that timeout limit
        to prevent reverting the changes.

        This is to ensure user verifies the changes went as planned and its working.
        """
        self._svc_part.checkin()

    @api_method(
        SystemGeneralCountryChoicesArgs,
        SystemGeneralCountryChoicesResult,
        roles=["SYSTEM_GENERAL_READ"],
        check_annotations=True,
    )
    def country_choices(self) -> dict[str, str]:
        """Return a dictionary whose keys represent the
        ISO 3166-1 alpha 2 country code and values represent
        the English short name (used in ISO 3166/MA)."""
        return dict(get_country_codes())

    @api_method(SystemGeneralKbdmapChoicesArgs, SystemGeneralKbdmapChoicesResult, check_annotations=True)
    async def kbdmap_choices(self) -> dict[str, str]:
        """Returns keyboard map choices."""
        return dict(sorted(kbdmap_choices(), key=lambda x: x[1]))

    @api_method(SystemGeneralTimezoneChoicesArgs, SystemGeneralTimezoneChoicesResult, check_annotations=True)
    def timezone_choices(self) -> dict[str, str]:
        """Returns available timezones."""
        return dict(_timezone.tz_choices())

    @api_method(
        SystemGeneralUiAddressChoicesArgs,
        SystemGeneralUiAddressChoicesResult,
        roles=["SYSTEM_GENERAL_READ"],
        check_annotations=True,
    )
    async def ui_address_choices(self) -> dict[str, str]:
        """Returns network interfaces that have statically configured
        IPv4 address(es). These addresses can be used to bind the UI
        server."""
        return await _ui.ui_address_choices(self.context)

    @api_method(
        SystemGeneralUiV6addressChoicesArgs,
        SystemGeneralUiV6addressChoicesResult,
        roles=["SYSTEM_GENERAL_READ"],
        check_annotations=True,
    )
    async def ui_v6address_choices(self) -> dict[str, str]:
        """Returns network interfaces that have statically configured
        IPv6 address(es). These addresses can be used to bind the UI
        server."""
        return await _ui.ui_v6address_choices(self.context)

    @api_method(
        SystemGeneralUiHttpsprotocolsChoicesArgs,
        SystemGeneralUiHttpsprotocolsChoicesResult,
        roles=["SYSTEM_GENERAL_READ"],
        check_annotations=True,
    )
    def ui_httpsprotocols_choices(self) -> dict[str, str]:
        """Returns available HTTPS protocols."""
        return {protocol: protocol for protocol in ("TLSv1", "TLSv1.1", "TLSv1.2", "TLSv1.3")}

    @api_method(
        SystemGeneralUiCertificateChoicesArgs,
        SystemGeneralUiCertificateChoicesResult,
        roles=["SYSTEM_GENERAL_READ"],
        check_annotations=True,
    )
    async def ui_certificate_choices(self) -> dict[int, str]:
        """Return available certificates that may be used to
        bind the webserver to when connecting via HTTPS protocol."""
        return await _ui.ui_certificate_choices(self.context)

    @api_method(
        SystemGeneralUiRestartArgs, SystemGeneralUiRestartResult, roles=["SYSTEM_GENERAL_WRITE"], check_annotations=True
    )
    async def ui_restart(self, delay: int) -> None:
        """
        Restart HTTP server to use latest UI settings.

        HTTP server will be restarted after ``delay`` seconds.
        """
        _ui.schedule_ui_restart(self.context, delay)

    @api_method(
        SystemGeneralLocalUrlArgs, SystemGeneralLocalUrlResult, roles=["SYSTEM_GENERAL_READ"], check_annotations=True
    )
    async def local_url(self) -> str:
        """
        Returns configured local url in the format of protocol://host:port.
        """
        return await _ui.local_url(self.context)

    @private
    async def apply_timezone_to_running_system(self) -> None:
        await _timezone.apply_timezone_to_running_system(self.context)

    @private
    async def effective_timezone(self) -> str:
        return await _timezone.effective_timezone(self.context)

    @private
    async def set_kbdlayout(self) -> None:
        await _keymap.set_kbdlayout(self.context)

    @private
    async def rollback(self) -> None:
        await self._svc_part.rollback()

    @private
    async def https_port_changed(self) -> tuple[bool, int]:
        return self._svc_part.https_port_changed()

    @private
    async def get_ui_urls(self) -> list[str]:
        return await _ui.get_ui_urls(self.context)

    @private
    async def get_ui_allowlist(self) -> list[str]:
        return self._svc_part.ui_allowlist

    @private
    async def update_ui_allowlist(self) -> None:
        await self._svc_part.update_ui_allowlist()


async def setup(middleware: Middleware) -> None:
    await middleware.call2(middleware.services.system.general.update_ui_allowlist)
