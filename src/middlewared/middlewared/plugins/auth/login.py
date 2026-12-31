from __future__ import annotations

import asyncio
import errno
import random
from typing import TYPE_CHECKING, Any, Literal

from pydantic import Secret
from truenas_pypam import PAMCode
import truenas_pyscram

from middlewared.api.base.server.ws_handler.rpc import RpcWebSocketApp
from middlewared.api.current import (
    AuthApiKeyPlain,
    AuthCommonOptions,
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
    AuthTokenPlain,
)
from middlewared.auth import AuthenticationContext, dump_credentials
from middlewared.service import CallError, ServiceContext
from middlewared.utils.auth import (
    AA_LEVEL1,
    CURRENT_AAL,
    AuthenticatorAssuranceLevel,
    AuthMech,
    aal_auth_mechanism_check,
)

from .login_ex_impl import (
    CredentialType,
    login_ex_api_key_plain,
    login_ex_oath_token,
    login_ex_password_plain,
    login_ex_scram,
    login_ex_token_plain,
)
from .me import me
from .tokens import DEFAULT_TOKEN_TTL, generate_token_impl

if TYPE_CHECKING:
    from middlewared.api.base.server.app import App
    from middlewared.auth import SessionManagerCredentials
    from middlewared.utils.account.authenticator import TrueNASAuthenticatorResponse

    from .sessions import SessionManager
    from .tokens import TokenManager


MIN_RECONNECT_TOKEN_TTL = 60

LoginData = AuthApiKeyPlain | AuthPasswordPlain | AuthTokenPlain | AuthOTPToken | AuthSCRAM
LoginResponse = (
    AuthRespSuccess
    | AuthRespAuthErr
    | AuthRespExpired
    | AuthRespOTPRequired
    | AuthRespAuthRedirect
    | AuthRespScram
    | AuthRespDenied
)
NO_USER_INFO_OPTIONS = AuthCommonOptions(user_info=False, reconnect_token=False)


async def check_auth_mechanism(
    context: ServiceContext,
    app: App,
    mechanism: AuthMech,
    auth_ctx: AuthenticationContext,
    level: AuthenticatorAssuranceLevel,
) -> None:
    # The current session may be in the middle of a challenge-response conversation
    # and so we need to validate that what we received from client was expected
    # next message.
    if auth_ctx.next_mech and mechanism is not auth_ctx.next_mech:
        expected = "<UNKNOWN>"

        if auth_ctx.auth_data:
            expected = auth_ctx.auth_data["user"]["username"]
            context.logger.debug(
                "%s: received auth mechanism for user %s while expecting next auth mechanism: %s",
                mechanism,
                expected,
                auth_ctx.next_mech,
            )

        else:
            context.logger.debug(
                "%s: received auth methanism whlie expected next auth mechanism: %s",
                mechanism,
                auth_ctx.next_mech,
            )

        if auth_ctx.next_mech is AuthMech.OTP_TOKEN:
            errmsg = (
                "Abandoning login attempt after being presented with requirement for second factor for authentication."
            )

            await context.middleware.log_audit_message(
                app,
                "AUTHENTICATION",
                {
                    "credentials": {
                        "credentials": "LOGIN_TWOFACTOR",
                        "credentials_data": {
                            "username": expected,
                        },
                    },
                    "error": errmsg,
                },
                False,
            )

        # Discard in-progress auth attempt
        auth_ctx.next_mech = None
        auth_ctx.auth_data = None

    # OTP tokens are only permitted when prompted
    if auth_ctx.next_mech is None and mechanism == AuthMech.OTP_TOKEN.name:
        raise CallError(f"{mechanism}: no authentication in progress", errno.EINVAL)

    # Verify that auth mechanism is permitted under authenticator assurance level
    if not aal_auth_mechanism_check(mechanism, level):
        # Per NIST SP 800-63B only permitted authenticator types may be used
        raise CallError(f"{mechanism}: mechanism is not supported at current authenticator level.", errno.EOPNOTSUPP)


def scram_username(client_first_message: str) -> str | None:
    try:
        username: str = truenas_pyscram.ClientFirstMessage(rfc_string=client_first_message).username
    except Exception:
        return None
    return username


async def refuse_connectd_login(
    context: ServiceContext, app: App, username: str | None, credentials: dict[str, Any]
) -> bool:
    """Whether to refuse a login because this remote access session may not log in to the account.

    The client gets the same reply after the same delay as for wrong credentials, so that a client key can't be used
    to guess the credentials of other accounts."""
    if app.origin is None or app.origin.tn_connectd is None:
        return False

    error = await context.call2(context.s.tn_connect.remote_login_error, app.origin.tn_connectd.key_id, username)
    if error is None:
        return False

    await context.middleware.log_audit_message(
        app, "AUTHENTICATION", {"credentials": credentials, "error": error}, False
    )
    await asyncio.sleep(CURRENT_AAL.get_delay_interval())
    return True


async def refuse_connectd_credentials(
    context: ServiceContext, app: App, auth_ctx: AuthenticationContext, cred: SessionManagerCredentials
) -> bool:
    """The same for valid credentials, whose account may only be known now."""
    username = cred.user["username"] if cred.is_user_session else None  # type: ignore[attr-defined]
    if not await refuse_connectd_login(context, app, username, dump_credentials(cred)):
        return False

    if auth_ctx.pam_hdl is not None:
        await context.to_thread(auth_ctx.pam_hdl.end)
        auth_ctx.pam_hdl = None

    return True


async def login_ex(
    context: ServiceContext,
    session_manager: SessionManager,
    token_manager: TokenManager,
    app: App,
    data: LoginData,
) -> LoginResponse:
    if await context.middleware.call("failover.licensed"):
        if await context.middleware.call("failover.status") == "BACKUP":
            try:
                rem_status = await context.middleware.call(
                    "failover.call_remote",
                    "failover.status",
                    [],
                    {"raise_connect_error": False, "timeout": 2, "connect_timeout": 2},
                )
                if rem_status == "MASTER":
                    return AuthRespAuthRedirect(
                        response_type="REDIRECT",
                        urls=await context.middleware.call("failover.call_remote", "failover.get_ips"),
                    )
            except Exception:
                context.logger.exception("Unhandled exception checking remote system")

        # NOTE: It's okay to fall through here on HA systems. If the creds are
        # correct then the caller can check the various failover endpoints to check
        # the overall HA status. Without falling through here, a user won't be able
        # to login via our API on an HA system. This puts the responsibiility of
        # the end-user (in this example, it's the local UI) on whether to show the
        # web page contents.

    if not isinstance(app, RpcWebSocketApp):
        raise CallError("Authentication is only supported for websocket sessions")

    mechanism = AuthMech[data.mechanism]
    if app.authentication_context is None:
        app.authentication_context = AuthenticationContext()

    auth_ctx = app.authentication_context

    await check_auth_mechanism(context, app, mechanism, auth_ctx, CURRENT_AAL.level)

    login_options = AuthCommonOptions()
    if not isinstance(data, AuthSCRAM):
        login_options = data.login_options

    credentials: dict[str, Any]
    if isinstance(data, AuthPasswordPlain | AuthApiKeyPlain):
        # Before PAM, whose replies can tell that the password of another account is right, such as by asking for its
        # second factor.
        cred_type = CredentialType.LOGIN_PASSWORD if isinstance(data, AuthPasswordPlain) else CredentialType.API_KEY
        credentials = {"credentials": cred_type.value, "credentials_data": {"username": data.username}}
        if await refuse_connectd_login(context, app, data.username, credentials):
            return AuthRespAuthErr(response_type="AUTH_ERR")
    elif isinstance(data, AuthSCRAM) and data.scram_type == "CLIENT_FIRST_MESSAGE":
        # The reply tells whether the account has the API key that the client names.
        username = scram_username(data.rfc_str)
        credentials = {"credentials": CredentialType.SCRAM.value, "credentials_data": {"username": username}}
        if await refuse_connectd_login(context, app, username, credentials):
            return AuthRespAuthErr(response_type="AUTH_ERR")

    auth_resp: TrueNASAuthenticatorResponse
    cred: SessionManagerCredentials | None
    match data:
        case AuthPasswordPlain():
            # Both of these mechanisms are de-factor username + password
            # combinations and pass through libpam.
            auth_resp, cred = await context.to_thread(
                login_ex_password_plain, context.middleware, app=app, auth_ctx=auth_ctx, auth_data=data
            )

            if auth_resp.code == PAMCode.PAM_CONV_AGAIN:
                # We have request for second factor and so we'll short-circuit response
                # here and prompt client for OATH token
                return AuthRespOTPRequired(response_type="OTP_REQUIRED", username=data.username)

        case AuthApiKeyPlain():
            # API key that we receive over wire is concatenation of the
            # datastore `id` of the particular key with the key itself,
            # delimited by a dash. <id>-<key>.
            auth_resp, cred = await context.to_thread(
                login_ex_api_key_plain, context.middleware, app=app, auth_ctx=auth_ctx, auth_data=data
            )

        case AuthOTPToken():
            # We've received a one-time password token based in response to our
            # response to an earlier authentication attempt. This means our auth
            # context has user information. We don't re-request username from the
            # client as this would open possibility of user trivially bypassing
            # 2FA.
            auth_resp, cred = await context.to_thread(
                login_ex_oath_token, context.middleware, app=app, auth_ctx=auth_ctx, auth_data=data
            )

        case AuthTokenPlain():
            # We've received a authentication token that _should_ have been
            # generated by `auth.generate_token`. For consistency with other
            # authentication methods a failure delay has been added, but this
            # may be removed more safely than for other authentication methods
            # since the tokens are short-lived.
            auth_resp, cred = await context.to_thread(
                login_ex_token_plain,
                context.middleware,
                app=app,
                auth_ctx=auth_ctx,
                auth_data=data,
                token_manager=token_manager,
            )

        case AuthSCRAM():
            auth_resp, cred = await context.to_thread(
                login_ex_scram, context.middleware, app=app, auth_ctx=auth_ctx, auth_data=data
            )

            match data.scram_type:
                case "CLIENT_FIRST_MESSAGE":
                    if auth_resp.code == PAMCode.PAM_CONV_AGAIN:
                        return AuthRespScram(
                            response_type="SCRAM_RESPONSE",
                            scram_type="SERVER_FIRST_RESPONSE",
                            rfc_str=auth_resp.reason,
                            user_info=None,
                        )

                case "CLIENT_FINAL_MESSAGE":
                    if auth_resp.code != PAMCode.PAM_SUCCESS or cred is None:
                        return AuthRespAuthErr(response_type="AUTH_ERR")

                    if await refuse_connectd_credentials(context, app, auth_ctx, cred):
                        return AuthRespAuthErr(response_type="AUTH_ERR")

                    await session_manager.login(app, cred)
                    auth_ctx.pam_hdl = None
                    return AuthRespScram(
                        response_type="SCRAM_RESPONSE",
                        scram_type="SERVER_FINAL_RESPONSE",
                        rfc_str=auth_resp.reason,
                        user_info=await me(context, app),
                    )

    match auth_resp.code:
        case PAMCode.PAM_SUCCESS:
            if cred is None:
                raise CallError(f"{mechanism}: authentication succeeded without credentials")

            if await refuse_connectd_credentials(context, app, auth_ctx, cred):
                return AuthRespAuthErr(response_type="AUTH_ERR")

            await session_manager.login(app, cred)

            user_info = None
            if login_options.user_info:
                user_info = await me(context, app)

            authenticator: Literal["LEVEL_1", "LEVEL_2"] = "LEVEL_2"
            if CURRENT_AAL.level is AA_LEVEL1:
                authenticator = "LEVEL_1"

            if cred.login_id.startswith("<ERROR"):
                # If we get here, it means that pam_truenas.so isn't present in
                # the truenas-session PAM configuration. Log an error and regenerate.
                context.logger.error(
                    "PAM stack failed to allocate session UUID. This may indicate a "
                    "configuration error: %s. Attempting to recover. Error: %s",
                    cred.dump(),
                    auth_ctx.pam_hdl and auth_ctx.pam_hdl.session_error,
                )
                await context.middleware.call("etc.generate", "pam")

            # Remove reference to pam handle. This ensures that logout occurs when
            # the SessionManagerCredential is deallocated or logout() explicitly called
            auth_ctx.pam_hdl = None

            reconnect_token = None
            if login_options.reconnect_token and cred.may_create_auth_token:
                if user_info is None:
                    user_info = await me(context, app)

                ttl = DEFAULT_TOKEN_TTL
                if "preferences" in user_info.attributes:
                    # Apply UI preferences to TTL for token
                    ui_ttl = user_info.attributes["preferences"].get("lifetime", DEFAULT_TOKEN_TTL)
                    if isinstance(ui_ttl, int) and ui_ttl >= MIN_RECONNECT_TOKEN_TTL:
                        ttl = ui_ttl

                # adjust potentially large UI lifetime down to the maximum session age
                ttl = min(ttl, CURRENT_AAL.level.max_session_age)

                # Attributes are not set for reconnect tokens. The token is single-use because the UI does
                # token chaining to avoid and catch token misuse.
                reconnect_token = await context.to_thread(
                    generate_token_impl,
                    context,
                    token_manager,
                    app,
                    ttl,
                    {},
                    True,
                    True,
                )

            if not login_options.user_info:
                user_info = None

            return AuthRespSuccess(
                response_type="SUCCESS",
                user_info=user_info,
                authenticator=authenticator,
                reconnect_token=reconnect_token,
            )
        case PAMCode.PAM_PERM_DENIED:
            # Special error code indicating that user lacks API access
            return AuthRespDenied(response_type="DENIED")
        case PAMCode.PAM_AUTH_ERR | PAMCode.PAM_USER_UNKNOWN:
            # We have to squash AUTH_ERR and USER_UNKNOWN into a generic response
            # to prevent unauthenticated remote clients from guessing valid usernames.
            return AuthRespAuthErr(response_type="AUTH_ERR")
        case PAMCode.PAM_ACCT_EXPIRED | PAMCode.PAM_NEW_AUTHTOK_REQD | PAMCode.PAM_CRED_EXPIRED:
            return AuthRespExpired(response_type="EXPIRED")
        case _:
            # This is unexpected and so we should generate a debug message
            # so that we can better handle in the future.
            context.logger.debug(
                "%s: unexpected response code [%d] to authentication request", mechanism, auth_resp.code
            )
            return AuthRespAuthErr(response_type="AUTH_ERR")


async def login(
    context: ServiceContext,
    session_manager: SessionManager,
    token_manager: TokenManager,
    app: App,
    username: str,
    password: Secret[str],
    otp_token: Secret[str | None],
) -> bool:
    resp = await login_ex(
        context,
        session_manager,
        token_manager,
        app,
        AuthPasswordPlain(
            mechanism="PASSWORD_PLAIN",
            username=username,
            password=password,
            login_options=NO_USER_INFO_OPTIONS,
        ),
    )

    match resp:
        case AuthRespSuccess():
            return True
        case AuthRespOTPRequired():
            otp_token_value = otp_token.get_secret_value()
            if otp_token_value is None:
                return False

            otp_resp = await login_ex(
                context,
                session_manager,
                token_manager,
                app,
                AuthOTPToken(
                    mechanism="OTP_TOKEN",
                    otp_token=Secret(otp_token_value),
                ),
            )
            return isinstance(otp_resp, AuthRespSuccess)
        case _:
            return False


async def login_with_api_key(
    context: ServiceContext,
    session_manager: SessionManager,
    token_manager: TokenManager,
    app: App,
    api_key: Secret[str],
) -> bool:
    api_key_value = api_key.get_secret_value()
    try:
        key_id = int(api_key_value.split("-")[0])
        key_entry = await context.call2(context.s.api_key.get_instance, key_id)
    except Exception:
        key_entry = None

    if not key_entry or key_entry.username is None:
        await asyncio.sleep(random.uniform(1, 2))
        await context.middleware.log_audit_message(
            app,
            "AUTHENTICATION",
            {
                "credentials": {
                    "credentials": "API_KEY",
                    "credentials_data": {
                        "username": None,
                        "api_key": api_key_value,
                    },
                },
                "error": "Invalid API key",
            },
            False,
        )
        return False

    resp = await login_ex(
        context,
        session_manager,
        token_manager,
        app,
        AuthApiKeyPlain(
            mechanism="API_KEY_PLAIN",
            username=key_entry.username,
            api_key=api_key,
            login_options=NO_USER_INFO_OPTIONS,
        ),
    )

    return isinstance(resp, AuthRespSuccess)


async def login_with_token(
    context: ServiceContext,
    session_manager: SessionManager,
    token_manager: TokenManager,
    app: App,
    token: Secret[str],
) -> bool:
    resp = await login_ex(
        context,
        session_manager,
        token_manager,
        app,
        AuthTokenPlain(
            mechanism="TOKEN_PLAIN",
            token=token,
            login_options=NO_USER_INFO_OPTIONS,
        ),
    )
    return isinstance(resp, AuthRespSuccess)
