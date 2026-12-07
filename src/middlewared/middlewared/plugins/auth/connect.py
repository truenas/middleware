from __future__ import annotations

from typing import TYPE_CHECKING

from truenas_pypam import PAMCode

from middlewared.api.current import UserGetUserObj
from middlewared.auth import UnixSocketSessionManagerCredentials
from middlewared.utils.account.authenticator import UnixPamAuthenticator

if TYPE_CHECKING:
    from middlewared.api.base.server.ws_handler.rpc import RpcWebSocketApp
    from middlewared.main import Middleware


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
