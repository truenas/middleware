from socket import AF_UNIX
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock, patch

import pytest
from truenas_pypam import PAMCode

from middlewared.plugins.account.privilege_compose import compose_privilege
from middlewared.plugins.auth.connect import check_permission
from middlewared.role import ROLES, RoleManager
from middlewared.utils.origin import ConnectionOrigin

CONNECTD_METHOD = {"method": "CALL", "resource": "tn_connect.config"}


async def connect(username, local):
    """Open a local socket session as `username`, and return the user it logged in and the middleware mock."""
    middleware = MagicMock()
    services = middleware.services
    middleware.role_manager = RoleManager(ROLES)
    middleware.role_manager.register_method("tn_connect.config", ["TRUENAS_CONNECT_READ"])
    middleware.role_manager.register_method("tn_connect.update", ["TRUENAS_CONNECT_WRITE"])

    context = Mock(middleware=middleware)
    context.call2 = AsyncMock(return_value=SimpleNamespace(enable_gpos_stig=False))

    async def call2(method, *args):
        if method is services.user.get_user_obj:
            return SimpleNamespace(pw_name=username)
        if method is services.privilege.compose_privilege:
            return await compose_privilege(context, *args)
        if method is services.auth.authenticate_user:
            return None
        raise AssertionError(f"Unexpected call: {method}")

    middleware.call2 = AsyncMock(side_effect=call2)
    middleware.run_in_thread = AsyncMock(side_effect=lambda f, *args: f(*args))
    services.auth.session_manager.login = AsyncMock()

    user_info = {"pw_name": username, "local": local, "account_attributes": []}
    app = Mock(origin=ConnectionOrigin(family=AF_UNIX, pid=1, uid=446, gid=446, loginuid=0xFFFFFFFF))
    with patch("middlewared.plugins.auth.connect.UnixPamAuthenticator") as authenticator:
        authenticator.return_value.authenticate.return_value = Mock(code=PAMCode.PAM_SUCCESS, user_info=user_info)
        await check_permission(middleware, app)

    login = services.auth.session_manager.login
    return login.call_args.args[1].user if login.called else None, middleware


@pytest.mark.asyncio
async def test_connectd_gets_only_its_role():
    user, middleware = await connect("truenas-connectd", True)

    privilege = user["privilege"]
    assert privilege.roles == {"TRUENAS_CONNECTD", "TRUENAS_CONNECT_READ", "NETWORK_GENERAL_READ"}
    assert privilege.allowlist == [CONNECTD_METHOD]
    assert not privilege.web_shell
    assert not privilege.webui_access


@pytest.mark.parametrize("username,local", [("truenas-connectd", False), ("someone", True)])
@pytest.mark.asyncio
async def test_other_accounts_need_a_privilege(username, local):
    user, middleware = await connect(username, local)

    assert user is None
    assert middleware.call2.call_args.args[0] is middleware.services.auth.authenticate_user
