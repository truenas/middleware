from __future__ import annotations

from typing import TYPE_CHECKING

from middlewared.api.current import AuthGenerateOnetimePassword
from middlewared.service import ServiceContext
from middlewared.service_exception import ValidationError, ValidationErrors
from middlewared.utils.auth import OTPW_MANAGER

if TYPE_CHECKING:
    from middlewared.api.base.server.app import App


def generate_onetime_password(context: ServiceContext, app: App, data: AuthGenerateOnetimePassword) -> str:
    credentials = app.authenticated_credentials
    # credentials that aren't associated with user sessions are root-equivalent
    account_admin = True
    if credentials is not None and credentials.is_user_session:
        account_admin = credentials.has_role("ACCOUNT_WRITE")

    username = data.username
    user_data = context.call_sync2(context.s.user.query, [["username", "=", username]])
    if not user_data:
        raise ValidationError("auth.generate_onetime_password.username", f"{username}: user does not exist.")

    verrors = ValidationErrors()

    if user_data[0].password_disabled:
        verrors.add(
            "auth.generate_onetime_password.username", f"{username}: password authentication is disabled for account."
        )

    if user_data[0].locked:
        verrors.add("auth.generate_onetime_password.username", f"{username}: account is locked.")

    verrors.check()

    return OTPW_MANAGER.generate_for_uid(user_data[0].uid, account_admin)
