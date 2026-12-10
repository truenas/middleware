from __future__ import annotations

from base64 import b32encode
from typing import TYPE_CHECKING

from middlewared.api import api_method
from middlewared.api.current import (
    TwoFactorAuthEntry,
    TwoFactorAuthUpdate,
    TwoFactorAuthUpdateArgs,
    TwoFactorAuthUpdateResult,
)
from middlewared.service import GenericConfigService, periodic, private
from middlewared.utils.crypto import ssl_random

from .twofactor_config import (
    TwoFactorAuthServicePart,
    TwoFactorUserConfig,
    TwoFactorUserSecret,
    get_ad_users,
    get_user_config,
    get_users_config,
    remove_expired_secrets,
)

if TYPE_CHECKING:
    from middlewared.main import Middleware


__all__ = ("TwoFactorAuthService",)


class TwoFactorAuthService(GenericConfigService[TwoFactorAuthEntry]):
    class Config:
        namespace = "auth.twofactor"
        cli_namespace = "auth.two_factor"
        role_prefix = "SYSTEM_SECURITY"
        entry = TwoFactorAuthEntry
        generic = True

    def __init__(self, middleware: Middleware) -> None:
        super().__init__(middleware)
        self._svc_part = TwoFactorAuthServicePart(self.context)

    @api_method(
        TwoFactorAuthUpdateArgs,
        TwoFactorAuthUpdateResult,
        audit="Update two-factor authentication service configuration",
        check_annotations=True,
    )
    async def do_update(self, data: TwoFactorAuthUpdate) -> TwoFactorAuthEntry:
        """
        ``window`` extends the validity to ``window`` many counter ticks before and after the current one.

        Update Two-Factor Authentication Service Configuration.
        """
        return await self._svc_part.do_update(data)

    @private
    async def get_user_config(self, user_id: int | str | None, local_user: bool) -> TwoFactorUserConfig:
        return await get_user_config(self.context, user_id, local_user)

    @private
    def generate_base32_secret(self) -> str:
        return b32encode(ssl_random(20)).decode()

    @private
    def get_users_config(self) -> list[TwoFactorUserSecret]:
        return get_users_config(self.context)

    @private
    async def get_ad_users(self) -> dict[str, int]:
        return await get_ad_users(self.context)

    @periodic(interval=86400, run_on_start=False)
    @private
    async def remove_expired_secrets(self) -> None:
        await remove_expired_secrets(self.context)
