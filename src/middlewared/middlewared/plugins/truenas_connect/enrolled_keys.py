"""The client keys that may open remote access sessions, and the account that each of them may log in to.

truenas-connectd reads the list, follows its changes and verifies that a client has its key. A key grants nothing by
itself: the client still has to log in.
"""

from __future__ import annotations

import asyncio
import contextlib
import errno
from typing import TYPE_CHECKING, Any

from middlewared.api.base import dump
from middlewared.api.current import (
    TrueNASConnectEnrolledKey,
    TrueNASConnectEnrollKey,
    TrueNASConnectEnrollKeyResponse,
    UserGetUserObj,
)
from middlewared.service import CallError, ValidationErrors
import middlewared.sqlalchemy as sa
from middlewared.utils.nss.nss_common import NssError
from middlewared.utils.privilege import credential_has_full_admin
from middlewared.utils.time_utils import utc_now

from .system_key import check_public_key, ensure_system_key, key_id

if TYPE_CHECKING:
    from middlewared.api.base.server.app import App
    from middlewared.service import ServiceContext


KEYS_DATASTORE = "truenas_connect.enrolled_key"
# Any user can enroll keys, and the daemon gets the whole list.
MAX_KEYS_PER_ACCOUNT = 20
# Also held to revoke the keys of a user or of all, so that a key that is being enrolled isn't left behind.
enroll_lock = asyncio.Lock()
send_lock = asyncio.Lock()


class TrueNASConnectEnrolledKeyModel(sa.Model):
    __tablename__ = "truenas_connect_enrolled_key"

    id = sa.Column(sa.Integer(), primary_key=True)
    key_id = sa.Column(sa.String(64), nullable=False, unique=True)
    public_key = sa.Column(sa.String(255), nullable=False)
    name = sa.Column(sa.String(200), nullable=False)
    uid = sa.Column(sa.Integer(), nullable=False)
    # Used only while the uid can't be looked up, such as when directory services are down.
    username = sa.Column(sa.String(255), nullable=False)
    created_at = sa.Column(sa.DateTime(), nullable=False)


def session_account(app: App | None) -> str | None:
    """The account that is logged in, if any."""
    if app is None or app.authenticated_credentials is None or not app.authenticated_credentials.is_user_session:
        return None
    username: str = app.authenticated_credentials.user["username"]  # type: ignore[attr-defined]
    return username


def may_access(app: App | None, account: str, *roles: str) -> bool:
    """Everybody has access to the keys of their own account, and these roles to those of every account."""
    if app is None:
        return True
    creds = app.authenticated_credentials
    if creds is None:
        # Logged out during the call.
        return False
    return (
        session_account(app) == account
        or credential_has_full_admin(creds)
        or any(creds.has_role(role) for role in roles)
    )


async def row_account(context: ServiceContext, row: dict[str, Any]) -> str:
    try:
        user = await context.call2(context.s.user.get_user_obj, UserGetUserObj(uid=row["uid"]))
    except (KeyError, NssError):
        username: str = row["username"]
        return username
    return user.pw_name


async def all_keys(context: ServiceContext) -> list[TrueNASConnectEnrolledKey]:
    locked = {
        user["uid"]
        for user in await context.middleware.call(
            "datastore.query", "account.bsdusers", [["locked", "=", True]], {"prefix": "bsdusr_"}
        )
    }
    return [
        TrueNASConnectEnrolledKey(
            key_id=row["key_id"],
            public_key=row["public_key"],
            name=row["name"],
            account=await row_account(context, row),
            created_at=row["created_at"],
            # truenas-connectd refuses the key and closes its sessions until the account is unlocked.
            revoked=row["uid"] in locked,
        )
        for row in await context.middleware.call("datastore.query", KEYS_DATASTORE, [], {"order_by": ["id"]})
    ]


async def send_keys_changed(context: ServiceContext) -> None:
    # The last event has to have the latest list.
    async with send_lock:
        keys = [dump(key) for key in await all_keys(context)]
        context.middleware.send_event("tn_connect.enrolled_keys", "CHANGED", fields={"keys": keys})


async def enrolled_keys_impl(context: ServiceContext, app: App | None) -> list[TrueNASConnectEnrolledKey]:
    return [
        key
        for key in await all_keys(context)
        if may_access(app, key.account, "TRUENAS_CONNECT_READ", "TRUENAS_CONNECTD")
    ]


async def enroll_key_impl(
    context: ServiceContext, app: App | None, data: TrueNASConnectEnrollKey
) -> TrueNASConnectEnrollKeyResponse:
    if app is not None and app.origin is not None and app.origin.tn_connectd is not None:
        raise CallError("A key can't be enrolled over a remote access session", errno.EPERM)

    id_, uid, username = "", -1, ""
    verrors = ValidationErrors()
    account = data.account or session_account(app)
    if account is None:
        verrors.add("tn_connect_enroll_key.account", "This field is required")
        raise verrors

    if not may_access(app, account, "TRUENAS_CONNECT_WRITE"):
        raise CallError("Not allowed to enroll a key for another account", errno.EACCES)

    # Parallel calls must not enroll a key twice or exceed the limit.
    async with enroll_lock:
        try:
            check_public_key(data.public_key)
        except ValueError:
            verrors.add(
                "tn_connect_enroll_key.public_key", "Must be an uncompressed P-384 public key (97 bytes) in base64"
            )
        else:
            id_ = key_id(data.public_key)
            if await context.middleware.call("datastore.query", KEYS_DATASTORE, [["key_id", "=", id_]]):
                verrors.add("tn_connect_enroll_key.public_key", "This key is already enrolled", errno.EEXIST)

        try:
            user = await context.call2(context.s.user.get_user_obj, UserGetUserObj(username=account))
            uid, username = user.pw_uid, user.pw_name
        except KeyError:
            verrors.add("tn_connect_enroll_key.account", "User does not exist")
        else:
            if not await context.call2(context.s.privilege.roles_for_user, account):
                verrors.add("tn_connect_enroll_key.account", "User has no API access")
            if len(await context.middleware.call("datastore.query", KEYS_DATASTORE, [["uid", "=", uid]])) >= (
                MAX_KEYS_PER_ACCOUNT
            ):
                verrors.add("tn_connect_enroll_key.account", f"User already has {MAX_KEYS_PER_ACCOUNT} keys")

        verrors.check()

        system_public_key = await ensure_system_key(context)
        await context.middleware.call(
            "datastore.insert",
            KEYS_DATASTORE,
            {
                "key_id": id_,
                "public_key": data.public_key,
                "name": data.name,
                "uid": uid,
                "username": username,
                "created_at": utc_now(),
            },
        )

    await send_keys_changed(context)
    return TrueNASConnectEnrollKeyResponse(key_id=id_, system_public_key=system_public_key)


async def revoke_key_impl(context: ServiceContext, app: App | None, id_: str) -> None:
    rows = await context.middleware.call("datastore.query", KEYS_DATASTORE, [["key_id", "=", id_]])
    if not rows or not may_access(app, await row_account(context, rows[0]), "TRUENAS_CONNECT_WRITE"):
        raise CallError("Key is not enrolled", errno.ENOENT)

    await revoke_keys(context, [["key_id", "=", id_]])


async def revoke_keys(context: ServiceContext, filters: list[Any]) -> None:
    async def revoke() -> None:
        async with enroll_lock:
            rows = await context.middleware.call("datastore.query", KEYS_DATASTORE, filters)
            if not rows:
                return
            await context.middleware.call("datastore.delete", KEYS_DATASTORE, filters)

        # truenas-connectd closes them too, but middleware doesn't rely on it.
        await context.call2(context.s.auth.close_connectd_connections, [row["key_id"] for row in rows])
        await send_keys_changed(context)

    # The caller's own connection may be closed, which cancels its calls.
    await asyncio.shield(context.middleware.create_task(revoke()))


async def revoke_user_keys_impl(context: ServiceContext, uid: int) -> None:
    await revoke_keys(context, [["uid", "=", uid]])


async def user_updated_impl(context: ServiceContext, uid: int) -> None:
    """Announce the keys of a user that may have been locked or unlocked."""
    rows = await context.middleware.call("datastore.query", KEYS_DATASTORE, [["uid", "=", uid]])
    if not rows:
        return

    if await context.middleware.call(
        "datastore.query", "account.bsdusers", [["uid", "=", uid], ["locked", "=", True]], {"prefix": "bsdusr_"}
    ):
        await context.call2(context.s.auth.close_connectd_connections, [row["key_id"] for row in rows])
    await send_keys_changed(context)


async def revoke_all_keys_impl(context: ServiceContext) -> None:
    await revoke_keys(context, [])


async def remote_login_error_impl(context: ServiceContext, id_: str, username: str | None) -> str | None:
    """Why `username` may not log in over a remote access session of the client key `id_`, if so.

    truenas-connectd also checks that remote access is on and the key is enrolled, but middleware doesn't rely on it.
    """
    config = await context.call2(context.s.tn_connect.config)
    if not config.remote_access_enabled:
        return "Remote access is off"

    if username:
        # The client may write the name in another way than the system does.
        with contextlib.suppress(KeyError, NssError):
            username = (await context.call2(context.s.user.get_user_obj, UserGetUserObj(username=username))).pw_name

    for key in await all_keys(context):
        if key.key_id == id_:
            if key.account != username:
                return "The client key is enrolled for another account"
            return "The account is locked" if key.revoked else None

    return "The client key is not enrolled"
