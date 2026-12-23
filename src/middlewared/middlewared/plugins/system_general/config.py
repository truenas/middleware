from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

from truenas_pylicensed.features import LicenseFeature

from middlewared.api.current import SystemGeneralEntry, SystemGeneralUpdate
from middlewared.async_validators import validate_port
from middlewared.service import ConfigServicePart, ValidationErrors
import middlewared.sqlalchemy as sa
from middlewared.utils.kbdmap_choices import kbdmap_choices
from middlewared.utils.security import GPOS_STIG_DEPRECATED_TLS_PROTOCOLS
from middlewared.utils.service.settings import SettingsHelper

from .keymap import set_kbdlayout
from .timezone import apply_timezone_to_running_system, tz_choices
from .ui import schedule_ui_restart, ui_address_choices, ui_v6address_choices

if TYPE_CHECKING:
    from middlewared.service import ServiceContext

settings = SettingsHelper()


class SystemGeneralModel(sa.Model):
    __tablename__ = "system_settings"

    id = sa.Column(sa.Integer(), primary_key=True)
    stg_guiaddress = sa.Column(sa.JSON(list))
    stg_guiv6address = sa.Column(sa.JSON(list))
    stg_guiallowlist = sa.Column(sa.JSON(list))
    stg_guiport = sa.Column(sa.Integer())
    stg_guihttpsport = sa.Column(sa.Integer())
    stg_guihttpsredirect = sa.Column(sa.Boolean())
    stg_guihttpsredirect_host = sa.Column(sa.String(253), nullable=True)
    stg_guihttpsprotocols = sa.Column(sa.JSON(list))
    stg_guix_frame_options = sa.Column(sa.String(120))
    stg_guiconsolemsg = sa.Column(sa.Boolean())
    stg_kbdmap = sa.Column(sa.String(120))
    stg_timezone = sa.Column(sa.String(120))
    stg_wizardshown = sa.Column(sa.Boolean())
    stg_pwenc_check = sa.Column(sa.String(100))
    stg_guicertificate_id = sa.Column(sa.ForeignKey("system_certificate.id"), index=True, nullable=True)
    stg_usage_collection = sa.Column(sa.Boolean(), nullable=True)
    stg_ds_auth = sa.Column(sa.Boolean())
    stg_local_administrator_set_up = sa.Column(sa.Boolean())


class SystemGeneralConfigServicePart(ConfigServicePart[SystemGeneralEntry]):
    _datastore = "system.settings"
    _datastore_prefix = "stg_"
    _entry = SystemGeneralEntry

    def __init__(self, context: ServiceContext) -> None:
        super().__init__(context)
        self._original_datastore: dict[str, Any] = {}
        self._rollback_timer: asyncio.TimerHandle | None = None
        self._changed_https_port: tuple[bool, int] = False, -1
        # Callers read the allowlist from this attribute and not from the database. This keeps it in sync with
        # HTTP service restarts. Otherwise a change to `ui_allowlist` would block or unblock new connections
        # before the explicit HTTP service restart. The HTTP configuration commit and rollback would also break.
        self.ui_allowlist: list[str] = []

    async def extend(self, data: dict[str, Any]) -> dict[str, Any]:
        for key in list(data):
            if key.startswith("gui"):
                data["ui_" + key[3:]] = data.pop(key)

        certificate = data["ui_certificate"]
        data["ui_certificate"] = None
        data["ui_certificate_name"] = None
        if certificate:
            data["ui_certificate"] = certificate["id"]
            data["ui_certificate_name"] = certificate["cert_name"]

        data["usage_collection_is_set"] = data["usage_collection"] is not None
        if data["usage_collection"] is None:
            # GPOS STIG mode must never show usage_collection as enabled.
            security_config = await self.call2(self.s.system.security.config)
            data["usage_collection"] = not security_config.enable_gpos_stig

        data.pop("pwenc_check")
        data.pop("local_administrator_set_up")

        return data

    @settings.fields_validator("ui_port", "ui_address")
    async def _validate_ui_port_address(
        self,
        verrors: ValidationErrors,
        /,
        ui_port: int,
        ui_address: list[str],
    ) -> None:
        for address in ui_address:
            verrors.extend(await validate_port(self.middleware, "ui_port", ui_port, "system.general", address))

    @settings.fields_validator("ui_httpsport", "ui_address")
    async def _validate_ui_httpsport_address(
        self,
        verrors: ValidationErrors,
        /,
        ui_httpsport: int,
        ui_address: list[str],
    ) -> None:
        for address in ui_address:
            verrors.extend(
                await validate_port(self.middleware, "ui_httpsport", ui_httpsport, "system.general", address)
            )

    @settings.fields_validator("ui_port", "ui_httpsport")
    async def _validate_ui_ports(self, verrors: ValidationErrors, /, ui_port: int, ui_httpsport: int) -> None:
        if ui_port == ui_httpsport:
            verrors.add("ui_port", 'Must be different from "ui_httpsport"')

    @settings.fields_validator("ds_auth")
    async def _validate_ds_auth(self, verrors: ValidationErrors, /, ds_auth: bool) -> None:
        if ds_auth:
            entitlement = await self.call2(self.s.truenas.entitlements.check, LicenseFeature.DIRECTORY_SERVICES_AUTH)
            if not entitlement.entitled:
                verrors.add("ds_auth", entitlement.message)

    @settings.fields_validator("kbdmap")
    async def _validate_kbdmap(self, verrors: ValidationErrors, /, kbdmap: str) -> None:
        if kbdmap not in dict(kbdmap_choices()):
            verrors.add("kbdmap", "Please enter a valid keyboard layout")

    @settings.fields_validator("timezone")
    async def _validate_timezone(self, verrors: ValidationErrors, /, timezone: str) -> None:
        if timezone not in dict(tz_choices()):
            verrors.add("timezone", "Timezone not known. Please select a valid timezone.")

    @settings.fields_validator("ui_address", "ui_v6address")
    async def _validate_ui_address(
        self,
        verrors: ValidationErrors,
        /,
        ui_address: list[str],
        ui_v6address: list[str],
    ) -> None:
        ip4_addresses_list = await ui_address_choices(self)
        ip6_addresses_list = await ui_v6address_choices(self)

        for ip4_address in ui_address:
            if ip4_address not in ip4_addresses_list:
                verrors.add("ui_address", f"{ip4_address} ipv4 address is not associated with this machine")

        for ip6_address in ui_v6address:
            if ip6_address not in ip6_addresses_list:
                verrors.add("ui_v6address", f"{ip6_address} ipv6 address is not associated with this machine")

        for key, wildcard, ips in [("ui_address", "0.0.0.0", ui_address), ("ui_v6address", "::", ui_v6address)]:
            if wildcard in ips and len(ips) > 1:
                verrors.add(key, f'When "{wildcard}" has been selected, selection of other addresses is not allowed')

    @settings.fields_validator("ui_certificate")
    async def _validate_ui_certificate(self, verrors: ValidationErrors, /, ui_certificate: int | None) -> None:
        if ui_certificate is None or not await self.call2(self.s.certificate.query, [["id", "=", ui_certificate]]):
            verrors.add("ui_certificate", "Please specify a valid certificate which exists in the system")
            return

        if cert_verrors := await self.call2(
            self.s.certificate.cert_services_validation, ui_certificate, "ui_certificate", False
        ):
            verrors.extend(cert_verrors)

    @settings.fields_validator("usage_collection")
    async def _validate_usage_collection(
        self,
        verrors: ValidationErrors,
        /,
        usage_collection: bool | None,
    ) -> None:
        security_config = await self.call2(self.s.system.security.config)
        if usage_collection and security_config.enable_gpos_stig:
            verrors.add("usage_collection", "Usage collection is not allowed in GPOS STIG mode")

    @settings.fields_validator("ui_httpsredirect")
    async def _validate_ui_httpsredirect(self, verrors: ValidationErrors, /, ui_httpsredirect: bool) -> None:
        if ui_httpsredirect:
            return

        security_config = await self.call2(self.s.system.security.config)
        if security_config.enable_gpos_stig:
            verrors.add(
                "ui_httpsredirect",
                "Redirection of HTTP requests to HTTPS may not be disabled in GPOS STIG mode",
            )

    @settings.fields_validator("ui_httpsprotocols")
    async def _validate_ui_httpsprotocols(
        self,
        verrors: ValidationErrors,
        /,
        ui_httpsprotocols: list[str],
    ) -> None:
        security_config = await self.call2(self.s.system.security.config)
        if not security_config.enable_gpos_stig:
            return

        if deprecated := GPOS_STIG_DEPRECATED_TLS_PROTOCOLS & set(ui_httpsprotocols):
            verrors.add(
                "ui_httpsprotocols",
                "The following HTTPS protocols are deprecated and may not be enabled in GPOS STIG "
                f"mode: {', '.join(sorted(deprecated))}",
            )
        elif not ui_httpsprotocols:
            verrors.add("ui_httpsprotocols", "At least one HTTPS protocol must be enabled in GPOS STIG mode")

    async def do_update(self, data: SystemGeneralUpdate) -> SystemGeneralEntry:
        update = data.model_dump()
        rollback_timeout: int | None = update.get("rollback_timeout")
        ui_restart_delay: int | None = update.get("ui_restart_delay")

        original_datastore = await self.middleware.call("datastore.config", self._datastore)
        if certificate := original_datastore["stg_guicertificate"]:
            original_datastore["stg_guicertificate"] = certificate["id"]

        old = await self.config()
        if not old.usage_collection_is_set:
            old = old.model_copy(update={"usage_collection": None})
        new = old.updated(data)

        await settings.validate(
            self,
            "general_settings",
            old.model_dump(expose_secrets=True),
            new.model_dump(expose_secrets=True),
        )

        db_payload = new.model_dump(expose_secrets=True)
        for key in ("id", "usage_collection_is_set", "ui_certificate_name"):
            db_payload.pop(key)
        for key in list(db_payload):
            if key.startswith("ui_"):
                db_payload["gui" + key[3:]] = db_payload.pop(key)

        await self.middleware.call(
            "datastore.update",
            self._datastore,
            old.id,
            db_payload,
            {"prefix": self._datastore_prefix},
        )

        if old.kbdmap != new.kbdmap:
            await set_kbdlayout(self)

        if old.timezone != new.timezone:
            await self.call2(self.s.zettarepl.update_config, {"timezone": new.timezone})
            await apply_timezone_to_running_system(self)
            if await self.middleware.call("failover.licensed"):
                try:
                    await self.middleware.call(
                        "failover.call_remote",
                        "system.general.apply_timezone_to_running_system",
                        [],
                        {"raise_connect_error": False, "timeout": 30},
                    )
                except Exception:
                    self.logger.warning("Failed to apply timezone on standby controller", exc_info=True)

        # Regenerate pam when ds_auth changes or when the UI certificate changes. The SCRAM-PLUS server
        # channel binding that pam_keyring publishes must track the served cert. The certificate switch path
        # does not hit the attachment delegate redeploy.
        if old.ds_auth != new.ds_auth or old.ui_certificate != new.ui_certificate:
            await self.middleware.call("etc.generate", "pam")
            if await self.middleware.call("failover.licensed"):
                try:
                    await self.middleware.call("failover.call_remote", "etc.generate", ["pam"])
                except Exception:
                    self.logger.warning("Failed to generate pam configuration on standby controller", exc_info=True)

        # A set self._changed_https_port[0] means an earlier update changed the port and nobody called
        # https_port_changed yet. Keep the flag set because the port still needs to apply.
        self._changed_https_port = (
            self._changed_https_port[0] or old.ui_httpsport != new.ui_httpsport,
            new.ui_httpsport,
        )

        await (await self.call2(self.s.service.control, "START", "ssl")).wait(raise_error=True)

        if rollback_timeout is not None:
            self._original_datastore = original_datastore
            self._rollback_timer = asyncio.get_event_loop().call_later(
                rollback_timeout,
                lambda: self.create_task(self.rollback()),
            )

        if ui_restart_delay is not None:
            schedule_ui_restart(self, ui_restart_delay)

        if (old.ui_port, old.ui_httpsport, old.ui_httpsredirect, old.ui_address, old.ui_v6address) != (
            new.ui_port,
            new.ui_httpsport,
            new.ui_httpsredirect,
            new.ui_address,
            new.ui_v6address,
        ):
            await self.middleware.call("system.reload_cli")

        return await self.config()

    def checkin_waiting(self) -> int | None:
        if self._rollback_timer:
            remaining = self._rollback_timer.when() - asyncio.get_event_loop().time()
            if remaining > 0:
                return int(remaining)

        return None

    def checkin(self) -> None:
        if self._rollback_timer:
            self._rollback_timer.cancel()

        self._rollback_timer = None
        self._original_datastore = {}

    async def rollback(self) -> None:
        if self._original_datastore:
            await self.middleware.call(
                "datastore.update",
                self._datastore,
                self._original_datastore["id"],
                {k: v for k, v in self._original_datastore.items() if k.startswith("stg_gui")},
            )
            schedule_ui_restart(self, 0)

            self._rollback_timer = None
            self._original_datastore = {}

    def https_port_changed(self) -> tuple[bool, int]:
        """Returns whether there is a pending HTTPS port to apply, with that port.
        The pending flag resets on each call.
        """
        ret = self._changed_https_port
        self._changed_https_port = False, -1
        return ret

    async def update_ui_allowlist(self) -> None:
        self.ui_allowlist = (await self.config()).ui_allowlist
