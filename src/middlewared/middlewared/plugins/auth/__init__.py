from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal

from middlewared.api import Event, api_method, private_method
from middlewared.api.base import Secret
from middlewared.api.base.server.ws_handler.rpc import RpcWebSocketApp
from middlewared.api.current import (
    AuthApiKeyPlain,
    AuthGenerateOnetimePassword,
    AuthGenerateOnetimePasswordArgs,
    AuthGenerateOnetimePasswordResult,
    AuthGenerateTokenArgs,
    AuthGenerateTokenResult,
    AuthLoginArgs,
    AuthLoginExArgs,
    AuthLoginExContinueArgs,
    AuthLoginExContinueResult,
    AuthLoginExResult,
    AuthLoginResult,
    AuthLoginWithApiKeyArgs,
    AuthLoginWithApiKeyResult,
    AuthLoginWithTokenArgs,
    AuthLoginWithTokenResult,
    AuthLogoutArgs,
    AuthLogoutResult,
    AuthMeArgs,
    AuthMechanismChoicesArgs,
    AuthMechanismChoicesResult,
    AuthMeResult,
    AuthOTPToken,
    AuthPasswordPlain,
    AuthRespAuthErr,
    AuthRespAuthRedirect,
    AuthRespDenied,
    AuthRespExpired,
    AuthRespOTPRequired,
    AuthRespScram,
    AuthRespSuccess,
    AuthSCRAM,
    AuthSessionsAddedEvent,
    AuthSessionsEntry,
    AuthSessionsRemovedEvent,
    AuthSetAttributeArgs,
    AuthSetAttributeResult,
    AuthTerminateOtherSessionsArgs,
    AuthTerminateOtherSessionsResult,
    AuthTerminateSessionArgs,
    AuthTerminateSessionResult,
    AuthTokenPlain,
    AuthUserInfo,
    QueryOptions,
)
from middlewared.service import Service, filterable_api_method, private
from middlewared.utils.auth import ShellAppType

from .assurance_level import (
    AssuranceLevel,
    get_authenticator_assurance_level,
    mechanism_choices,
    set_authenticator_assurance_level,
)
from .authenticate import authenticate_root, authenticate_user
from .connect import check_permission
from .login import login, login_ex, login_with_api_key, login_with_token
from .me import me, set_attribute
from .onetime_password import generate_onetime_password
from .sessions import (
    SessionManager,
    close_connectd_connections_impl,
    sessions_impl,
    terminate_other_sessions_impl,
    terminate_session_impl,
)
from .tokens import (
    ShellApplicationToken,
    Token,
    TokenManager,
    generate_token_impl,
    get_token_for_action_impl,
    get_token_for_shell_application_impl,
    get_token_impl,
)
from .twofactor import TwoFactorAuthService

if TYPE_CHECKING:
    from middlewared.api.base.server.app import App
    from middlewared.api.base.types import HttpVerb
    from middlewared.auth import TokenSessionManagerCredentials
    from middlewared.main import Middleware
    from middlewared.utils.account.authenticator import UserPamAuthenticatorPasswdDict
    from middlewared.utils.origin import ConnectionOrigin


__all__ = ("AuthService", "Token", "TokenManager")


class AuthService(Service):
    class Config:
        cli_namespace = "auth"
        events = [
            Event(
                name="auth.sessions",
                description="Notification of new and removed sessions.",
                roles=["FULL_ADMIN"],
                models={
                    "ADDED": AuthSessionsAddedEvent,
                    "REMOVED": AuthSessionsRemovedEvent,
                },
            )
        ]

    session_manager = SessionManager()

    token_manager = TokenManager()

    def __init__(self, middleware: Middleware) -> None:
        super().__init__(middleware)
        self.session_manager.middleware = middleware
        self.twofactor = TwoFactorAuthService(middleware)

    @filterable_api_method(
        item=AuthSessionsEntry,
        roles=["AUTH_SESSIONS_READ"],
        pass_app=True,
        pass_app_require=True,
        check_annotations=True,
    )
    def sessions(
        self,
        app: App,
        filters: list[Any],
        options: QueryOptions,
    ) -> list[AuthSessionsEntry] | AuthSessionsEntry | int:
        """
        Returns a list of active auth sessions.

        The ``credentials_data`` object varies by ``credentials`` type: password and socket sessions include
        ``username``; API key sessions additionally include ``api_key`` (id and name); token sessions include
        ``parent`` (the originating credential) and optionally ``username``.

        Example::

            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "auth.sessions",
                "params": []
            }
        """
        return sessions_impl(self.session_manager, app, filters, options)

    @api_method(
        AuthTerminateSessionArgs,
        AuthTerminateSessionResult,
        roles=["AUTH_SESSIONS_WRITE"],
        check_annotations=True,
    )
    async def terminate_session(self, id_: str) -> bool:
        """
        Terminates session ``id``.
        """
        return await terminate_session_impl(self.session_manager, self.token_manager, id_)

    @api_method(
        AuthTerminateOtherSessionsArgs,
        AuthTerminateOtherSessionsResult,
        roles=["AUTH_SESSIONS_WRITE"],
        pass_app=True,
        check_annotations=True,
    )
    async def terminate_other_sessions(self, app: App) -> Literal[True]:
        """
        Terminates all other sessions (except the current one).
        """
        await terminate_other_sessions_impl(self.session_manager, self.token_manager, app)
        return True

    @private
    async def close_connectd_connections(self, key_ids: list[str] | None) -> None:
        """
        Close the remote access connections of these client keys, or all of them if `None`.

        This does not wait until they are closed. Closing a connection cancels its calls.
        """
        close_connectd_connections_impl(self.middleware, self.token_manager, key_ids)

    @api_method(
        AuthGenerateOnetimePasswordArgs,
        AuthGenerateOnetimePasswordResult,
        roles=["ACCOUNT_WRITE"],
        audit="Generate onetime password for user",
        pass_app=True,
        pass_app_require=True,
        check_annotations=True,
    )
    def generate_onetime_password(self, app: App, data: AuthGenerateOnetimePassword) -> str:
        """
        Generate a password for the specified username that may be used only a single time to authenticate
        to TrueNAS. This may be used by server administrators to allow users authenticate and then set
        a proper password and two-factor authentication token.
        """
        return generate_onetime_password(self.context, app, data)

    @api_method(
        AuthGenerateTokenArgs,
        AuthGenerateTokenResult,
        audit="Generate authentication token for session",
        authorization_required=False,
        pass_app=True,
        check_annotations=True,
    )
    def generate_token(
        self,
        app: App,
        ttl: int | None,
        attrs: dict[str, Any],
        match_origin: bool,
        single_use: bool,
    ) -> str:
        """
        Generate a token to be used for authentication.

        .. note::

            This method is not supported when server security requires replay-resistant
            authentication as part of GPOS STIG requirements.
        """
        return generate_token_impl(self.context, self.token_manager, app, ttl, attrs, match_origin, single_use)

    @private
    def get_token(self, token_id: str, origin: ConnectionOrigin) -> Token | None:
        return get_token_impl(self.token_manager, token_id, origin)

    @private_method(pass_app=True, pass_app_require=True, check_annotations=True)
    def get_token_for_action(
        self,
        app: App,
        token_id: str,
        origin: ConnectionOrigin,
        method: HttpVerb,
        resource: str,
    ) -> TokenSessionManagerCredentials | None:
        return get_token_for_action_impl(self.token_manager, app, token_id, origin, method, resource)

    @private
    def get_token_for_shell_application(
        self,
        token_id: str,
        origin: ConnectionOrigin,
        shell_type: ShellAppType = ShellAppType.HOST,
    ) -> ShellApplicationToken | None:
        return get_token_for_shell_application_impl(self.token_manager, token_id, origin, ShellAppType(shell_type))

    @api_method(
        AuthLoginArgs,
        AuthLoginResult,
        cli_private=True,
        authentication_required=False,
        pass_app=True,
        removed_in="v28",
        check_annotations=True,
    )
    async def login(self, app: App, username: str, password: Secret[str], otp_token: Secret[str | None]) -> bool:
        """
        Authenticate session using username and password.

        Deprecated and removed in v28. Use :method:`auth.login_ex` with ``mechanism="PASSWORD_PLAIN"``
        (and :method:`auth.login_ex_continue` with ``mechanism="OTP_TOKEN"`` for the second factor).
        """
        return await login(
            self.context,
            self.session_manager,
            self.token_manager,
            app,
            username,
            password,
            otp_token,
        )

    @private
    async def set_authenticator_assurance_level(self, level: str) -> None:
        """
        See NIST SP 800-63B Section 4:
        https://nvlpubs.nist.gov/nistpubs/specialpublications/nist.sp.800-63b.pdf
        """
        self.logger.warning("Setting AAL to %s", level)
        set_authenticator_assurance_level(level)

    @private
    async def get_authenticator_assurance_level(self) -> AssuranceLevel:
        """
        See NIST SP 800-63B Section 4:
        https://nvlpubs.nist.gov/nistpubs/specialpublications/nist.sp.800-63b.pdf

        And descriptions in middlewared/utils/auth.py
        """
        return get_authenticator_assurance_level()

    @api_method(
        AuthMechanismChoicesArgs,
        AuthMechanismChoicesResult,
        authentication_required=False,
        pass_app=True,
        check_annotations=True,
    )
    async def mechanism_choices(self, app: App) -> list[str]:
        """Get the list of authentication mechanisms available for :method:`auth.login_ex`."""
        return mechanism_choices(app)

    @api_method(
        AuthLoginExContinueArgs,
        AuthLoginExContinueResult,
        cli_private=True,
        authentication_required=False,
        pass_app=True,
        check_annotations=True,
    )
    async def login_ex_continue(
        self,
        app: App,
        login_data: AuthOTPToken,
    ) -> (
        AuthRespSuccess
        | AuthRespAuthErr
        | AuthRespExpired
        | AuthRespOTPRequired
        | AuthRespAuthRedirect
        | AuthRespDenied
    ):
        """
        Continue an in-progress authentication attempt. This endpoint should be called to continue
        an :method:`auth.login_ex` attempt that returned a ``response_type`` of ``OTP_REQUIRED``,
        submitting the one-time password via the ``OTP_TOKEN`` mechanism.

        This is a convenience wrapper around :method:`auth.login_ex` for API consumers.

        The ``response_type`` of the result indicates the outcome of this authentication step:

        - ``SUCCESS`` -- authentication completed and a session was established.
        - ``OTP_REQUIRED`` -- the one-time password token was rejected; the client may call this
          endpoint again with a correct token.
        - ``AUTH_ERR`` -- an invalid one-time password token was submitted too many times.
        """
        resp = await login_ex(self.context, self.session_manager, self.token_manager, app, login_data)
        assert not isinstance(resp, AuthRespScram)
        return resp

    @api_method(
        AuthLoginExArgs,
        AuthLoginExResult,
        cli_private=True,
        authentication_required=False,
        pass_app=True,
        check_annotations=True,
    )
    async def login_ex(
        self,
        app: App,
        login_data: AuthApiKeyPlain | AuthPasswordPlain | AuthTokenPlain | AuthOTPToken | AuthSCRAM,
    ) -> (
        AuthRespSuccess
        | AuthRespAuthErr
        | AuthRespExpired
        | AuthRespOTPRequired
        | AuthRespAuthRedirect
        | AuthRespScram
        | AuthRespDenied
    ):
        """
        Authenticate using one of a variety of mechanisms.

        The mechanism is selected by the ``mechanism`` field of the request, and the set of
        supported mechanisms will be expanded in future releases.

        .. warning::

            Mechanisms with a ``_PLAIN`` suffix involve passing plain-text passwords or
            password-equivalent strings and should not be used over untrusted or insecure
            transport.

        The ``response_type`` of the result indicates the outcome of the current authentication
        step and whether further action is required to complete authentication:

        - ``SUCCESS`` -- authentication completed and a session was established.
        - ``OTP_REQUIRED`` -- the account requires a one-time password; the client must continue
          authentication by submitting the token via the ``OTP_TOKEN`` mechanism.
        - ``AUTH_ERR`` -- generic authentication failure corresponding to ``PAM_AUTH_ERR`` and
          ``PAM_USER_UNKNOWN`` from libpam. Returned when the account does not exist or the
          credential is incorrect.
        - ``EXPIRED`` -- the supplied credential is expired and not suitable for authentication.
        - ``REDIRECT`` -- authentication must be performed on a different server.

        A JSON-RPC ``error`` response (code ``-32001``, *Method call error*) is returned instead
        of a result in the following cases:

        - a multistep challenge-response mechanism is in progress and the supplied ``mechanism``
          does not match the expected next step (errno ``EBUSY``)
        - the ``OTP_TOKEN`` mechanism is used without a preceding step having requested it
          (errno ``EINVAL``)
        - the current authenticator assurance level prohibits the supplied mechanism
          (errno ``EOPNOTSUPP``)
        """
        return await login_ex(self.context, self.session_manager, self.token_manager, app, login_data)

    @api_method(
        AuthLoginWithApiKeyArgs,
        AuthLoginWithApiKeyResult,
        cli_private=True,
        authentication_required=False,
        pass_app=True,
        removed_in="v28",
        check_annotations=True,
    )
    async def login_with_api_key(self, app: App, api_key: Secret[str]) -> bool:
        """
        Authenticate session using API Key.

        Deprecated and removed in v28. Use :method:`auth.login_ex` with ``mechanism="API_KEY_PLAIN"``
        (or ``mechanism="SCRAM"`` for SCRAM-based authentication).
        """
        return await login_with_api_key(self.context, self.session_manager, self.token_manager, app, api_key)

    @api_method(
        AuthLoginWithTokenArgs,
        AuthLoginWithTokenResult,
        cli_private=True,
        authentication_required=False,
        pass_app=True,
        check_annotations=True,
    )
    async def login_with_token(self, app: App, token: Secret[str]) -> bool:
        """
        Authenticate session using token generated with :method:`auth.generate_token`.
        """
        return await login_with_token(self.context, self.session_manager, self.token_manager, app, token)

    @api_method(
        AuthLogoutArgs,
        AuthLogoutResult,
        cli_private=True,
        authorization_required=False,
        pass_app=True,
        check_annotations=True,
    )
    async def logout(self, app: App) -> Literal[True]:
        """
        Deauthenticates an app and if a token exists, removes that from the
        session.
        """
        if isinstance(app, RpcWebSocketApp):
            await self.middleware.event_source_manager.unsubscribe_app(app)

        await self.session_manager.logout(app)
        return True

    @api_method(
        AuthMeArgs,
        AuthMeResult,
        authorization_required=False,
        pass_app=True,
        pass_app_require=True,
        check_annotations=True,
    )
    async def me(self, app: App) -> AuthUserInfo:
        """
        Returns currently logged-in user.
        """
        return await me(self.context, app)

    @api_method(
        AuthSetAttributeArgs,
        AuthSetAttributeResult,
        authorization_required=False,
        pass_app=True,
        check_annotations=True,
    )
    async def set_attribute(self, app: App, key: str, value: Any) -> None:
        """
        Set current user's ``attributes`` dictionary ``key`` to ``value``.

        e.g. Setting ``key="foo"`` ``value="var"`` will result in ``{"attributes": {"foo": "bar"}}``.

        Attributes set here will appear in the :method:`auth.me` response under the ``attributes`` field.

        .. important::

            This endpoint exists solely for the use of the TrueNAS UX team. The data stored in these
            attributes *must* be considered opaque from the perspective of the middleware backend,
            with specific documented exceptions. This endpoint should not be used or relied on by any
            third-party scripts or workflows.

        .. warning::

            This endpoint is not intended for storing security-sensitive information. The backend
            storage for this data is not encrypted, and it is indexed by unix user id rather than
            database ID which exposes a risk of stale settings being reused if a new user gets
            assigned the same unix user id as a previously-existing one. This is of particular
            concern when users are provided by directory services.
        """
        await set_attribute(self.context, app, key, value)

    @private
    async def authenticate_user(self, user: UserPamAuthenticatorPasswdDict | None) -> dict[str, Any] | None:
        """
        Return information for middleware credential based on the specified `user`.
        This is currently called from authentication helper functions in auth/login_ex_impl.py
        which implement username + password or API key authentication for remote users,
        and from check_permission (auth/connect.py) called by `core.on_connect` for AF_UNIX based sessions.

        `user` is a fully populated passwd dict containing optional `grouplist` key.

        Returns either None (indicating no middleware credential) or dict containing cred information.
        This method should not raise exceptions.
        """
        return await authenticate_user(self.context, user)

    @private
    async def authenticate_root(self) -> dict[str, Any]:
        return await authenticate_root(self.context)


def setup(middleware: Middleware) -> None:
    middleware.register_hook("core.on_connect", check_permission)
