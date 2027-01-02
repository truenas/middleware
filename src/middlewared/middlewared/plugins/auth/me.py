from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from middlewared.api.base import dump, validate
from middlewared.api.current import (
    AuthUserInfo,
    ComposedPrivilege,
    QueryOptions,
    UserGetUserObj,
    UserGetUserObjData,
    UserTwofactorConfigEntry,
)
from middlewared.auth import TokenSessionManagerCredentials, UserSessionManagerCredentials
from middlewared.service import CallError, ServiceContext
from middlewared.service_exception import MatchNotFound
import middlewared.sqlalchemy as sa

if TYPE_CHECKING:
    from middlewared.api.base.server.app import App
    from middlewared.auth import SessionManagerCredentials


ATTRIBUTES_LOCK = asyncio.Lock()


class UserWebUIAttributeModel(sa.Model):
    __tablename__ = "account_bsdusers_webui_attribute"

    id = sa.Column(sa.Integer(), primary_key=True)
    uid = sa.Column(sa.Integer(), unique=True)
    attributes = sa.Column(sa.JSON(dict))


@dataclass(slots=True, frozen=True, kw_only=True)
class AuthenticatedUser:
    user_obj: UserGetUserObjData
    privilege: ComposedPrivilege
    account_attributes: list[str]


async def me(context: ServiceContext, app: App) -> AuthUserInfo:
    user = await authenticated_user(context, app)

    attributes = {}
    if attrs := await _attributes(context, user.user_obj.pw_uid):
        attributes = attrs["attributes"]

    twofactor_config: UserTwofactorConfigEntry | None
    try:
        twofactor_config = await context.call2(context.s.user.twofactor_config, user.user_obj.pw_name)
    except Exception:
        context.logger.error("%s: failed to look up 2fa details", user.user_obj.pw_name, exc_info=True)
        twofactor_config = None

    return validate(
        AuthUserInfo,
        {
            **dump(user.user_obj),
            "attributes": attributes,
            "two_factor_config": twofactor_config,
            "privilege": user.privilege,
            "account_attributes": user.account_attributes,
        },
    )


async def set_attribute(context: ServiceContext, app: App, key: str, value: Any) -> None:
    user = await authenticated_user(context, app)

    async with ATTRIBUTES_LOCK:
        if attrs := await _attributes(context, user.user_obj.pw_uid):
            await context.middleware.call(
                "datastore.update",
                "account.bsdusers_webui_attribute",
                attrs["id"],
                {"attributes": {**attrs["attributes"], key: value}},
            )
        else:
            await context.middleware.call(
                "datastore.insert",
                "account.bsdusers_webui_attribute",
                {
                    "uid": user.user_obj.pw_uid,
                    "attributes": {key: value},
                },
            )


async def authenticated_user(context: ServiceContext, app: App) -> AuthenticatedUser:
    credentials: SessionManagerCredentials | None = app.authenticated_credentials
    session_privilege = None
    if isinstance(credentials, TokenSessionManagerCredentials):
        if credentials.is_user_session:
            session_privilege = credentials.user["privilege"]

        if root_credentials := credentials.token.root_credentials():
            credentials = root_credentials

    if credentials is None:
        raise CallError("You are not logged in")

    if not isinstance(credentials, UserSessionManagerCredentials):
        raise CallError(f"You are logged in using {credentials.class_name()}")

    if session_privilege is None:
        session_privilege = credentials.user["privilege"]

    username = credentials.user["username"]

    account_attributes = credentials.user["account_attributes"].copy()
    # Local accounts may have hit soft limit for requiring password change
    # If they hit a hard limit then they wouldn't be here (auth would have failed)
    if "LOCAL" in account_attributes:
        user_entry = await context.call2(
            context.s.user.query, [["username", "=", username], ["local", "=", True]], QueryOptions(get=True)
        )
        if user_entry.password_change_required:
            account_attributes.append("PASSWORD_CHANGE_REQUIRED")

    return AuthenticatedUser(
        user_obj=await context.call2(context.s.user.get_user_obj, UserGetUserObj(username=username)),
        privilege=session_privilege,
        account_attributes=account_attributes,
    )


async def _attributes(context: ServiceContext, uid: int) -> dict[str, Any] | None:
    try:
        row: dict[str, Any] = await context.middleware.call(
            "datastore.query",
            "account.bsdusers_webui_attribute",
            [["uid", "=", uid]],
            {"get": True},
        )
    except MatchNotFound:
        return None

    return row
