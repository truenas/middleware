from configparser import ConfigParser
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from middlewared.plugins.etc import EtcService
from middlewared.plugins.truenas_connect import connectd


def general(**overrides: Any) -> SimpleNamespace:
    defaults: dict[str, Any] = dict(
        ui_httpsredirect=False,
        ui_port=80,
        ui_httpsport=443,
        ui_address=["0.0.0.0"],
        ui_v6address=["::"],
    )
    return SimpleNamespace(**(defaults | overrides))


def tnc(**overrides: Any) -> dict[str, Any]:
    defaults: dict[str, Any] = dict(
        enabled=True,
        status="CONFIGURED",
        jwt_token="header.payload.signature",
        registration_details={"account_id": "account-1", "system_id": "system-1"},
        api_base_url="https://api.example.net/",
    )
    return defaults | overrides


@pytest.mark.parametrize(
    "api_base_url,expected",
    [
        ("https://api.example.net/", "wss://api.example.net/v1/nas"),
        ("https://api.example.net", "wss://api.example.net/v1/nas"),
        ("https://api.example.net:8443/", "wss://api.example.net:8443/v1/nas"),
        ("https://example.net/connect/", "wss://example.net/connect/v1/nas"),
    ],
)
def test_signaling_url(api_base_url, expected):
    assert connectd.signaling_url(api_base_url) == expected


def test_turn_hosts_are_the_api_host():
    assert connectd.turn_hosts("https://api.example.net:8443/") == ["api.example.net"]


@pytest.mark.parametrize(
    "settings,expected",
    [
        ({}, "http://127.0.0.1"),
        ({"ui_port": 8080}, "http://127.0.0.1:8080"),
        ({"ui_httpsredirect": True}, "https://127.0.0.1"),
        ({"ui_httpsredirect": True, "ui_httpsport": 8443}, "https://127.0.0.1:8443"),
        ({"ui_address": ["192.0.2.10"]}, "http://[::1]"),
        ({"ui_address": ["127.0.0.1"], "ui_v6address": []}, "http://127.0.0.1"),
    ],
)
def test_bridge_url(settings, expected):
    assert connectd.bridge_url(general(**settings)) == expected


@pytest.mark.parametrize(
    "overrides",
    [
        {"enabled": False},
        {"status": "CLAIM_TOKEN_MISSING"},
        {"status": "CERT_GENERATION_IN_PROGRESS"},
        {"jwt_token": None},
        {"registration_details": {}},
    ],
)
def test_no_config_unless_configured(overrides):
    assert connectd.render_config(tnc(**overrides), general()) is None


def test_bootstrap_file():
    (entry,) = EtcService.GROUPS[connectd.ETC_GROUP].entries
    assert f"/etc/{entry.path}" == connectd.CONFIG_PATH == "/etc/truenas-connectd.conf"
    assert entry.mode == 0o600
    assert entry.checkpoint is None


def test_config():
    config = ConfigParser(interpolation=None)
    config.optionxform = str
    config.read_string(connectd.render_config(tnc(api_base_url="https://api.example.net:8443/a%20b/"), general()))
    assert config.sections() == ["connectd"]
    assert not config.defaults()
    assert dict(config["connectd"]) == {
        "signaling_url": "wss://api.example.net:8443/a%20b/v1/nas",
        "registration_credential": "header.payload.signature",
        "bridge_url": "http://127.0.0.1",
        "turn_hosts": "api.example.net",
    }


def test_system_id_is_live_middleware_state():
    changed = tnc(registration_details={"account_id": "account-1", "system_id": "system-2"})
    assert connectd.render_config(changed, general()) == connectd.render_config(tnc(), general())


@pytest.mark.parametrize("separator", ["\n", "\r", "\r\n", "\0"])
def test_invalid_credential_is_not_written_or_logged(separator, caplog):
    token = f"secret-token{separator}extra_ca_file=/tmp/ca.pem"
    assert connectd.render_config(tnc(jwt_token=token), general()) is None
    assert "secret-token" not in caplog.text


def test_invalid_api_url_is_not_written():
    assert connectd.render_config(tnc(api_base_url="https://api.example.net/\nrelay_only=true"), general()) is None


def test_without_credential():
    config = connectd.render_config(tnc(), general())
    rotated = connectd.render_config(tnc(jwt_token="rotated"), general())
    assert config != rotated
    assert connectd.without_credential(config) == connectd.without_credential(rotated)
    assert connectd.without_credential(None) is None


def context_for(running: bool) -> MagicMock:
    ctx = MagicMock()
    ctx.middleware.call = AsyncMock()
    ctx.middleware.run_in_thread = AsyncMock()
    job = MagicMock()
    job.wait = AsyncMock(return_value=True)

    async def call2(method, *args):
        if method is ctx.s.service.get_state:
            return SimpleNamespace(running=running)
        if method is ctx.s.service.control:
            return job
        raise AssertionError(f"unexpected call2: {method}")

    ctx.call2 = AsyncMock(side_effect=call2)
    return ctx


def control_verbs(ctx: MagicMock) -> list[str]:
    return [c.args[1] for c in ctx.call2.call_args_list if c.args[0] is ctx.s.service.control]


async def run_sync(ctx: MagicMock, wanted: str | None, current: str | None = None) -> None:
    ctx.middleware.run_in_thread.return_value = current
    with patch.object(connectd, "connectd_config_impl", AsyncMock(return_value=wanted)):
        await connectd.sync(ctx)


@pytest.mark.asyncio
async def test_no_config_on_standby():
    ctx = context_for(running=False)
    ctx.middleware.call.return_value = False
    assert await connectd.connectd_config_impl(ctx) is None
    ctx.middleware.call.assert_awaited_once_with("failover.is_single_master_node")
    ctx.call2.assert_not_awaited()


@pytest.mark.asyncio
async def test_sync_stops_and_removes_config_when_not_configured():
    ctx = context_for(running=True)
    await run_sync(ctx, wanted=None)
    assert control_verbs(ctx) == ["STOP"]
    ctx.middleware.call.assert_awaited_with("etc.generate", connectd.ETC_GROUP)


@pytest.mark.asyncio
async def test_sync_removes_config_when_stopped_and_not_configured():
    ctx = context_for(running=False)
    await run_sync(ctx, wanted=None)
    assert control_verbs(ctx) == []
    ctx.middleware.call.assert_awaited_with("etc.generate", connectd.ETC_GROUP)


@pytest.mark.asyncio
async def test_sync_starts_when_configured():
    ctx = context_for(running=False)
    await run_sync(ctx, wanted=connectd.render_config(tnc(), general()))
    assert control_verbs(ctx) == ["START"]


@pytest.mark.asyncio
async def test_sync_leaves_daemon_running_on_a_new_credential():
    ctx = context_for(running=True)
    await run_sync(
        ctx,
        wanted=connectd.render_config(tnc(jwt_token="rotated"), general()),
        current=connectd.render_config(tnc(), general()),
    )
    assert control_verbs(ctx) == []
    ctx.middleware.call.assert_awaited_with("etc.generate", connectd.ETC_GROUP)


@pytest.mark.asyncio
async def test_sync_restarts_on_other_changes():
    ctx = context_for(running=True)
    await run_sync(
        ctx,
        wanted=connectd.render_config(tnc(), general(ui_port=8080)),
        current=connectd.render_config(tnc(), general()),
    )
    assert control_verbs(ctx) == ["RESTART"]


@pytest.mark.asyncio
async def test_sync_restarts_when_config_is_missing():
    ctx = context_for(running=True)
    await run_sync(ctx, wanted=connectd.render_config(tnc(), general()), current=None)
    assert control_verbs(ctx) == ["RESTART"]
