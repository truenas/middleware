from __future__ import annotations

from typing import TYPE_CHECKING, Any

from truenas_pypam import PAMCode

from middlewared.api.current import UserGetUserObj
from middlewared.auth import UnixSocketSessionManagerCredentials
from middlewared.utils import CONNECTD_USERNAME
from middlewared.utils.account.authenticator import UnixPamAuthenticator, UserPamAuthenticatorPasswdDict

if TYPE_CHECKING:
    from middlewared.api.base.server.ws_handler.rpc import RpcWebSocketApp
    from middlewared.main import Middleware


async def authenticate_connectd(middleware: Middleware, user: UserPamAuthenticatorPasswdDict) -> dict[str, Any]:
    """Credentials for truenas-connectd: its own role and nothing else, whatever groups the account is in."""
    return {
        "username": user["pw_name"],
        "account_attributes": user["account_attributes"],
        "privilege": await middleware.call2(
            middleware.services.privilege.compose_privilege,
            [{"roles": ["TRUENAS_CONNECTD"], "web_shell": False}],
        ),
    }


async def check_permission(middleware: Middleware, app: RpcWebSocketApp) -> None:
    """Authenticates connections coming from loopback and from root user."""
    origin = app.origin
    if origin is None or not origin.is_unix_family:
        return

    if origin.uid == 0 and not origin.session_is_interactive:
        # We can bypass more complex privilege composition for internal root sessions
        authenticator = UnixPamAuthenticator(username="root", origin=origin)
        user = await middleware.call2(middleware.services.auth.authenticate_root)
        resp = await middleware.run_in_thread(authenticator.authenticate, "root", "")
        if resp.code != PAMCode.PAM_SUCCESS:
            middleware.logger.error("root: AF_UNIX authentication for user failed: %s", resp.reason)
    else:
        # We first have to convert the UID to a username to send to PAM. The PAM
        # authenticator will handle retrieving group membership and setting account flags
        try:
            user_info = await middleware.call2(
                middleware.services.user.get_user_obj,
                UserGetUserObj(uid=origin.uid),
            )
        except KeyError:
            # User does not exist
            return

        authenticator = UnixPamAuthenticator(username=user_info.pw_name, origin=origin)
        resp = await middleware.run_in_thread(authenticator.authenticate, user_info.pw_name, "")
        if resp.code != PAMCode.PAM_SUCCESS:
            middleware.logger.error("%s: AF_UNIX authentication for user failed: %s", user_info.pw_name, resp.reason)
            return

        # Use the user_info from the authenticator (contains more information than user.get_user_obj)
        # to generate the credentials dict that will be inserted as the SessionManagerCredentials.
        authenticated_user: dict[str, Any] | None
        if resp.user_info and resp.user_info["local"] and resp.user_info["pw_name"] == CONNECTD_USERNAME:
            authenticated_user = await authenticate_connectd(middleware, resp.user_info)
        else:
            authenticated_user = await middleware.call2(middleware.services.auth.authenticate_user, resp.user_info)

        if authenticated_user is None:
            # User may not have privileges to TrueNAS
            return

        user = authenticated_user

    await middleware.services.auth.session_manager.login(app, UnixSocketSessionManagerCredentials(user, authenticator))
    if not authenticator.session_uuid:
        middleware.logger.error(
            "PAM stack failed to allocate session UUID. This may indicate a configuration error. Attempting to "
            "recover. Error: %s",
            authenticator.session_error,
        )
        await middleware.call("etc.generate", "pam")
