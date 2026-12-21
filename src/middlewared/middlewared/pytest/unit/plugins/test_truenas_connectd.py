from configparser import ConfigParser
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from mako.template import Template
import pytest

from middlewared.plugins.etc import EtcService, FileShouldNotExist, RendererType
from middlewared.plugins.truenas_connect import connectd


def render(data: connectd.ConnectdRenderData | None) -> str:
    group = EtcService.GROUPS[connectd.ETC_GROUP]
    (entry,) = group.entries
    (method,) = group.ctx
    path = Path(__file__).resolve().parents[3] / "etc_files" / f"{entry.path}.mako"
    return Template(filename=str(path)).render(render_ctx={method.method: data}, FileShouldNotExist=FileShouldNotExist)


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
    data = connectd.render_data(tnc(**overrides), general())
    assert data is None
    with pytest.raises(FileShouldNotExist):
        render(data)


def test_bootstrap_file():
    (entry,) = EtcService.GROUPS[connectd.ETC_GROUP].entries
    assert entry.renderer_type == RendererType.MAKO
    assert f"/etc/{entry.path}" == connectd.CONFIG_PATH == "/etc/truenas-connectd.conf"
    assert entry.mode == 0o600
    assert entry.checkpoint is None


def test_config():
    config = ConfigParser(interpolation=None)
    config.optionxform = str
    data = connectd.render_data(tnc(api_base_url="https://api.example.net:8443/a%20b/"), general())
    assert "header.payload.signature" not in repr(data)
    config.read_string(render(data))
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
    assert connectd.render_data(changed, general()) == connectd.render_data(tnc(), general())


@pytest.mark.parametrize("separator", ["\n", "\r", "\r\n", "\0"])
def test_invalid_credential_is_not_written_or_logged(separator, caplog):
    token = f"secret-token{separator}extra_ca_file=/tmp/ca.pem"
    assert connectd.render_data(tnc(jwt_token=token), general()) is None
    assert "secret-token" not in caplog.text


def test_invalid_api_url_is_not_written():
    assert connectd.render_data(tnc(api_base_url="https://api.example.net/\nrelay_only=true"), general()) is None


@pytest.fixture
def config_path(tmp_path, monkeypatch):
    path = tmp_path / "truenas-connectd.conf"
    monkeypatch.setattr(connectd, "CONFIG_PATH", str(path))
    return path


def context_for(running: bool) -> MagicMock:
    ctx = MagicMock()
    ctx.middleware.call = AsyncMock()
    ctx.middleware.run_in_thread = AsyncMock(side_effect=lambda fn: fn())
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


async def run_sync(ctx: MagicMock, wanted: connectd.ConnectdRenderData | None) -> None:
    with patch.object(connectd, "connectd_render_data_impl", AsyncMock(return_value=wanted)):
        await connectd.sync(ctx)


@pytest.mark.asyncio
async def test_no_config_on_standby():
    ctx = context_for(running=False)
    ctx.middleware.call.return_value = False
    assert await connectd.connectd_render_data_impl(ctx) is None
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
    await run_sync(ctx, wanted=connectd.render_data(tnc(), general()))
    assert control_verbs(ctx) == ["START"]


@pytest.mark.asyncio
async def test_sync_leaves_daemon_running_on_a_new_credential(config_path):
    ctx = context_for(running=True)
    config_path.write_text(render(connectd.render_data(tnc(), general())))
    wanted = connectd.render_data(tnc(jwt_token="rotated"), general())
    ctx.middleware.call.side_effect = lambda *_: config_path.write_text(render(wanted))
    await run_sync(ctx, wanted)
    assert "registration_credential = rotated" in config_path.read_text()
    assert control_verbs(ctx) == []
    ctx.middleware.call.assert_awaited_with("etc.generate", connectd.ETC_GROUP)


@pytest.mark.asyncio
@pytest.mark.parametrize("missing", [False, True])
async def test_sync_restarts_on_changed_or_missing_config(config_path, missing):
    ctx = context_for(running=True)
    if not missing:
        config_path.write_text(render(connectd.render_data(tnc(), general())))
    wanted = connectd.render_data(tnc(), general(ui_port=8080))
    ctx.middleware.call.side_effect = lambda *_: config_path.write_text(render(wanted))
    await run_sync(ctx, wanted)
    assert control_verbs(ctx) == ["RESTART"]


@pytest.mark.asyncio
async def test_sync_stops_if_registration_disappears_during_generation(config_path):
    ctx = context_for(running=True)
    wanted = connectd.render_data(tnc(), general())
    config_path.write_text(render(wanted))
    ctx.middleware.call.side_effect = lambda *_: config_path.unlink()
    await run_sync(ctx, wanted)
    assert control_verbs(ctx) == ["STOP"]
