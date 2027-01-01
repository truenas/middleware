from __future__ import annotations

import base64
import contextlib
from dataclasses import dataclass
from typing import Any

from middlewared.api.base import updated
from middlewared.api.current import TwoFactorAuthEntry, TwoFactorAuthUpdate
from middlewared.service import CallError, ConfigServicePart, ServiceContext
from middlewared.service.ha_synchronization import (
    ControlServiceAction,
    EtcGenerateAction,
    HaSynchronizationActions,
    ha_synchronization,
)
from middlewared.service_exception import ValidationErrors
import middlewared.sqlalchemy as sa
from middlewared.utils.directoryservices.constants import DSStatus, DSType


class TwoFactoryUserAuthModel(sa.Model):
    __tablename__ = "account_twofactor_user_auth"

    id = sa.Column(sa.Integer(), primary_key=True)
    secret = sa.Column(sa.EncryptedText(), nullable=True, default=None)
    user_id = sa.Column(sa.ForeignKey("account_bsdusers.id", ondelete="CASCADE"), index=True, nullable=True)
    user_sid = sa.Column(sa.String(length=255), nullable=True, index=True, unique=True)
    otp_digits = sa.Column(sa.Integer(), default=6)
    interval = sa.Column(sa.Integer(), default=30)


class TwoFactorAuthModel(sa.Model):
    __tablename__ = "system_twofactorauthentication"

    id = sa.Column(sa.Integer(), primary_key=True)
    services = sa.Column(sa.JSON(dict), default={})
    enabled = sa.Column(sa.Boolean(), default=False)
    window = sa.Column(sa.Integer(), default=0)


@dataclass(slots=True, frozen=True, kw_only=True)
class TwoFactorUserConfig:
    id: int | None
    secret: str | None
    interval: int
    otp_digits: int
    exists: bool


@dataclass(slots=True, frozen=True, kw_only=True)
class TwoFactorUserSecret:
    username: str
    secret_hex: str
    row_id: int
    ad_user: bool
    otp_digits: int
    interval: int


class TwoFactorAuthServicePart(ConfigServicePart[TwoFactorAuthEntry]):
    _datastore = "system.twofactorauthentication"
    _entry = TwoFactorAuthEntry

    def extend(self, data: dict[str, Any]) -> dict[str, Any]:
        data["services"].setdefault("ssh", False)
        return data

    async def do_update(self, data: TwoFactorAuthUpdate) -> TwoFactorAuthEntry:
        verrors = ValidationErrors()
        security = await self.call2(self.s.system.security.config)

        old_config = await self.config()
        config = updated(old_config, data)

        if security.enable_gpos_stig:
            if not config.enabled:
                verrors.add(
                    "auth_twofactor_update.enable",
                    "Two factor authentication may not be disabled in General Purpose OS STIG mode.",
                )

            if not config.services.ssh:
                verrors.add(
                    "auth_twofactor_update.services.ssh",
                    "Two factor authentication for ssh service is required in General Purpose OS STIG mode.",
                )

        verrors.check()
        if config == old_config:
            return config

        async with ha_synchronization(
            HaSynchronizationActions(
                self,
                [
                    ControlServiceAction("RELOAD", "ssh"),
                    ControlServiceAction("RELOAD", "user"),
                    EtcGenerateAction("pam"),
                ],
            ),
            data.force is True,
        ):
            await self._update(config)

            # It's possible we have stale authenticator assurance level. An example is
            # we were standby controller and for some reason a reboot failed after disabling
            # STIG, then the admin chooses to fail over manually to server in unclean state
            # We know that AAL has to be level 1 when 2FA is disabled
            if not config.enabled:
                await self.call2(self.s.auth.set_authenticator_assurance_level, "LEVEL_1")

        return await self.config()


async def get_user_config(context: ServiceContext, user_id: int | str | None, local_user: bool) -> TwoFactorUserConfig:
    if local_user:
        filters = [["user_id", "=", user_id], ["user_sid", "=", None]]
    else:
        filters = [["user_sid", "=", user_id], ["user_id", "=", None]]

    if config := await context.middleware.call("datastore.query", "account.twofactor_user_auth", filters):
        return TwoFactorUserConfig(
            id=config[0]["id"],
            secret=config[0]["secret"],
            interval=config[0]["interval"],
            otp_digits=config[0]["otp_digits"],
            exists=True,
        )

    return TwoFactorUserConfig(id=None, secret=None, interval=30, otp_digits=6, exists=False)


def get_users_config(context: ServiceContext) -> list[TwoFactorUserSecret]:
    users = []
    mapping = {
        user.sid: user
        for user in context.call_sync2(context.s.user.query, [["local", "=", False], ["sid", "!=", None]])
    }
    for config in context.middleware.call_sync(
        "datastore.query", "account.twofactor_user_auth", [["secret", "!=", None]]
    ):
        username = None
        ad_user = False
        if config["user"]:
            username = config["user"]["bsdusr_username"]
        elif user := mapping.get(config["user_sid"]):
            username = user.username
            ad_user = True

        if username:
            users.append(
                TwoFactorUserSecret(
                    username=username,
                    secret_hex=base64.b16encode(base64.b32decode(config["secret"])).decode(),
                    row_id=config["id"],
                    ad_user=ad_user,
                    otp_digits=config["otp_digits"],
                    interval=config["interval"],
                )
            )

    return users


async def get_ad_users(context: ServiceContext) -> dict[str, int]:
    return {
        entry["user_sid"]: entry["id"]
        for entry in await context.middleware.call(
            "datastore.query", "account.twofactor_user_auth", [["user_sid", "!=", None]]
        )
    }


async def remove_expired_secrets(context: ServiceContext) -> None:
    ds = await context.middleware.call("directoryservices.status")
    if ds["type"] != DSType.AD.value or ds["status"] != DSStatus.HEALTHY.name:
        return

    ad_users = await get_ad_users(context)

    with contextlib.suppress(CallError):
        for unmapped_user_sid in (await context.middleware.call("idmap.convert_sids", list(ad_users)))["unmapped"]:
            await context.middleware.call(
                "datastore.delete", "account.twofactor_user_auth", ad_users[unmapped_user_sid]
            )
