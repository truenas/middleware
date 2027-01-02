from __future__ import annotations

from collections.abc import Collection
from datetime import timedelta
import time
from typing import TYPE_CHECKING, Any

from truenas_pypam import PAMCode

from middlewared.api.base import validate
from middlewared.api.base.server.ws_handler.rpc import RpcWebSocketAppEvent
from middlewared.api.current import AuthSessionsEntry, QueryOptions
from middlewared.auth import TruenasNodeSessionManagerCredentials, dump_credentials
from middlewared.service import CallError
from middlewared.utils.filter_list import filter_list
from middlewared.utils.time_utils import utc_now

if TYPE_CHECKING:
    from middlewared.api.base.server.app import App
    from middlewared.api.base.server.ws_handler.rpc import RpcWebSocketApp
    from middlewared.auth import SessionManagerCredentials
    from middlewared.main import Middleware

    from .tokens import TokenManager


class SessionManager:
    def __init__(self) -> None:
        self.sessions: dict[str, Session] = {}
        self.middleware: Middleware

    async def login(self, app: RpcWebSocketApp, credentials: SessionManagerCredentials) -> None:
        if app.authenticated:
            await self.middleware.run_in_thread(credentials.login)
            self.sessions[app.session_id].credentials = credentials
            app.authenticated_credentials = credentials
            await self.middleware.log_audit_message(
                app,
                "AUTHENTICATION",
                {
                    "credentials": dump_credentials(credentials),
                    "error": None,
                },
                True,
            )
            return

        resp = await self.middleware.run_in_thread(credentials.login)
        if resp.code != PAMCode.PAM_SUCCESS:
            raise CallError(f"Login with credentials failed: {resp.reason}")

        session = Session(self, credentials, app)
        self.sessions[app.session_id] = session

        app.authenticated_credentials = credentials
        app.register_callback(RpcWebSocketAppEvent.MESSAGE, self._app_on_message)
        app.register_callback(RpcWebSocketAppEvent.CLOSE, self._app_on_close)

        if not is_internal_session(session):
            self.middleware.send_event("auth.sessions", "ADDED", fields=dict(id=app.session_id, **session.dump()))
            await self.middleware.log_audit_message(
                app,
                "AUTHENTICATION",
                {
                    "credentials": dump_credentials(credentials),
                    "error": None,
                },
                True,
            )

    async def logout(self, app: App) -> None:
        if session := self.sessions.get(app.session_id):
            if not (internal_session := is_internal_session(session)):
                assert app.authenticated_credentials is not None
                await self.middleware.log_audit_message(
                    app,
                    "LOGOUT",
                    {
                        "credentials": dump_credentials(app.authenticated_credentials),
                    },
                    True,
                )

            del self.sessions[app.session_id]
            app.authentication_context = None
            app.authenticated_credentials = None  # Must happen before awaiting

            await self.middleware.run_in_thread(session.credentials.logout)

            if not internal_session:
                self.middleware.send_event("auth.sessions", "REMOVED", fields=dict(id=app.session_id))
        else:
            app.authenticated_credentials = None

    async def _app_on_message(self, app: RpcWebSocketApp, message: Any, /) -> None:
        session = self.sessions.get(app.session_id)
        if session is None:
            app.authenticated_credentials = None
            return

        if not session.credentials.is_valid():
            await self.logout(app)
            return

        session.credentials.notify_used()

    async def _app_on_close(self, app: RpcWebSocketApp, /) -> None:
        await self.logout(app)


class Session:
    def __init__(self, manager: SessionManager, credentials: SessionManagerCredentials, app: RpcWebSocketApp):
        self.manager = manager
        self.credentials = credentials
        self.app = app

        self.created_at = time.monotonic()

    def dump(self) -> dict[str, Any]:
        return {
            "origin": str(self.app.origin),
            **dump_credentials(self.credentials),
            "created_at": utc_now() - timedelta(seconds=time.monotonic() - self.created_at),
            "secure_transport": self.app.origin.secure_transport,
        }


def is_internal_session(session: Session) -> bool:
    try:
        is_root_sock = session.app.origin.is_unix_family and session.app.origin.uid == 0
        if is_root_sock:
            return True
    except AttributeError:
        # session.app.origin can be NoneType
        pass

    if isinstance(session.app.authenticated_credentials, TruenasNodeSessionManagerCredentials):
        return True

    return False


def sessions_impl(
    session_manager: SessionManager,
    app: App,
    filters: list[Any],
    options: QueryOptions,
) -> list[AuthSessionsEntry] | AuthSessionsEntry | int:
    return filter_list(
        [
            validate(
                AuthSessionsEntry,
                {
                    "id": session_id,
                    "current": app.session_id == session_id,
                    "internal": is_internal_session(session),
                    **session.dump(),
                },
            )
            for session_id, session in sorted(session_manager.sessions.items(), key=lambda t: t[1].created_at)
        ],
        filters,
        options,
        AuthSessionsEntry,
    )


async def terminate_session_impl(session_manager: SessionManager, token_manager: TokenManager, id_: str) -> bool:
    session = session_manager.sessions.get(id_)
    if session is None:
        return False

    token_manager.destroy_by_session_id(id_)

    await session.app.ws.close()
    return True


def close_connectd_connections_impl(
    middleware: Middleware,
    token_manager: TokenManager,
    key_ids: Collection[str] | None,
) -> None:
    # Not only the logged in ones: a login that was allowed just before must not succeed.
    for app in middleware.get_wsclients():
        if app.origin is None or app.origin.tn_connectd is None:
            continue
        if key_ids is not None and app.origin.tn_connectd.key_id not in key_ids:
            continue

        token_manager.destroy_by_session_id(app.session_id)
        # In the background: truenas-connectd may not answer, and the caller may be one of these connections.
        middleware.create_task(close_connection(middleware, app))


async def close_connection(middleware: Middleware, app: RpcWebSocketApp) -> None:
    try:
        await app.ws.close()
    except Exception:
        middleware.logger.error("%s: failed to close the connection", app.origin, exc_info=True)


async def terminate_other_sessions_impl(
    session_manager: SessionManager,
    token_manager: TokenManager,
    app: App,
) -> None:
    errors = []
    for session_id, session in list(session_manager.sessions.items()):
        if session_id == app.session_id:
            continue

        if is_internal_session(session):
            continue

        try:
            await terminate_session_impl(session_manager, token_manager, session_id)
        except Exception as e:
            errors.append(str(e))

    if errors:
        raise CallError("\n".join(["Unable to terminate all sessions:"] + errors))
