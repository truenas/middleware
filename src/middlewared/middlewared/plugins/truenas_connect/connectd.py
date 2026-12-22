"""truenas-connectd, the daemon on the NAS for what TrueNAS Connect does here, starting with remote access.

Middleware writes its configuration, /etc/truenas-connectd.conf, and runs it while TrueNAS Connect is
configured and the network activity settings allow it. Otherwise it stops the daemon and removes the file, which
holds the registration credential.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import logging
import typing
import urllib.parse

from truenas_connect_utils.config import get_account_id_and_system_id

from middlewared.service_exception import CallError

from .internal import config_internal
from .utils import CONFIGURED_TNC_STATES

if typing.TYPE_CHECKING:
    from middlewared.api.current import SystemGeneralEntry
    from middlewared.main import Middleware
    from middlewared.service import ServiceContext


logger = logging.getLogger("truenas_connect")

SERVICE = "truenas_connectd"
# Covers this daemon only: the rest of TrueNAS Connect does not check network activity yet (see tnc_request).
NETWORK_ACTIVITY = "truenas_connect"
ETC_GROUP = "truenas_connectd"
CONFIG_PATH = "/etc/truenas-connectd.conf"
sync_lock = asyncio.Lock()


@dataclass(frozen=True, slots=True)
class ConnectdRenderData:
    signaling_url: str
    registration_credential: str = field(repr=False)
    bridge_url: str
    turn_hosts: list[str]


def signaling_url(api_base_url: str) -> str:
    """Connect's signaling endpoint for the NAS: the API's host over wss://, at /v1/nas."""
    url = urllib.parse.urlsplit(urllib.parse.urljoin(api_base_url, "v1/nas"))
    return urllib.parse.urlunsplit(url._replace(scheme="wss"))


def turn_hosts(api_base_url: str) -> list[str]:
    """Connect serves STUN and TURN on the API's host."""
    host = urllib.parse.urlsplit(api_base_url).hostname
    return [host] if host else []


def bridge_url(general: SystemGeneralEntry) -> str:
    """nginx on a loopback address, as the web UI serves it.

    With the HTTPS redirect on, plain HTTP only redirects, so the bridge uses HTTPS. The daemon skips certificate
    checks for loopback targets.
    """
    if general.ui_httpsredirect:
        scheme, port, default_port = "https", general.ui_httpsport, 443
    else:
        scheme, port, default_port = "http", general.ui_port, 80

    v4 = {str(ip) for ip in general.ui_address}
    v6 = {str(ip) for ip in general.ui_v6address}
    if v4 & {"0.0.0.0", "127.0.0.1"}:
        host = "127.0.0.1"
    elif v6 & {"::", "::1"}:
        host = "[::1]"
    else:
        logger.warning(
            "The web UI does not listen on a loopback address, so truenas-connectd cannot reach middleware through it"
        )
        host = "127.0.0.1"

    return f"{scheme}://{host}" + ("" if port == default_port else f":{port}")


def should_run(tnc_config: dict[str, typing.Any]) -> bool:
    """Whether TrueNAS Connect is configured: enabled and registered, as for the heartbeat."""
    return bool(
        tnc_config["enabled"]
        and tnc_config["status"] in CONFIGURED_TNC_STATES
        and tnc_config.get("jwt_token")
        and get_account_id_and_system_id(tnc_config)
    )


def render_data(tnc_config: dict[str, typing.Any], general: SystemGeneralEntry) -> ConnectdRenderData | None:
    """Bootstrap INI only. The daemon follows registration_details.system_id via tn_connect.config."""
    if not should_run(tnc_config):
        return None

    api_base_url = str(tnc_config["api_base_url"])
    credential = tnc_config["jwt_token"]
    # Raw INI has no string quoting. Neither a JWT nor an encoded URL should contain whitespace or controls.
    if any(not value.isprintable() or " " in value for value in (credential, api_base_url)):
        logger.error("truenas-connectd: invalid registration credential or API URL")
        return None

    return ConnectdRenderData(
        signaling_url=signaling_url(api_base_url),
        registration_credential=credential,
        bridge_url=bridge_url(general),
        turn_hosts=turn_hosts(api_base_url),
    )


def read_restart_settings() -> list[str] | None:
    """Compare the actual template output, ignoring the credential the daemon rereads on refusal."""
    try:
        with open(CONFIG_PATH) as f:
            return [line for line in f if line.partition("=")[0].strip() != "registration_credential"]
    except FileNotFoundError:
        return None


async def activity_allowed(context: ServiceContext) -> bool:
    allowed: bool = await context.middleware.call("network.general.can_perform_activity", NETWORK_ACTIVITY)
    return allowed


async def connectd_render_data_impl(context: ServiceContext) -> ConnectdRenderData | None:
    if not await context.middleware.call("failover.is_single_master_node"):
        return None

    if not await activity_allowed(context):
        return None

    general = await context.call2(context.s.system.general.config)
    return render_data(await config_internal(context), general)


async def control(context: ServiceContext, verb: typing.Literal["START", "STOP", "RESTART"]) -> None:
    job = await context.call2(context.s.service.control, verb, SERVICE)
    if not await job.wait(raise_error=True):
        logger.warning("truenas-connectd: %s failed", verb.lower())


async def is_stopped(context: ServiceContext) -> bool:
    """Whether systemd neither runs the daemon nor is about to. A daemon that is starting, or waiting to be restarted
    after a crash, is "activating": `service.get_state` does not count it as running, but it still has to be stopped."""
    return await context.call2(context.s.service.get_unit_state, SERVICE) in ("inactive", "failed")


async def connectd_sync_impl(context: ServiceContext) -> None:
    """Make the daemon and its configuration follow TrueNAS Connect: run it while TrueNAS Connect is configured and its
    network activity is allowed, with an up-to-date configuration, and stop it and remove the configuration
    otherwise."""
    async with sync_lock:
        try:
            await sync(context)
        except Exception:
            logger.error("Failed to bring truenas-connectd in line with TrueNAS Connect", exc_info=True)


async def connectd_check_denied_impl(context: ServiceContext) -> None:
    """Raise if the daemon is still up although its network activity is denied. `connectd_sync` only logs failures."""
    if not await activity_allowed(context) and not await is_stopped(context):
        raise CallError(
            "The network settings were saved, but TrueNAS Connect remote access could not be stopped and may still be "
            "connected."
        )


async def sync(context: ServiceContext) -> None:
    if await connectd_render_data_impl(context) is None:
        if not await is_stopped(context):
            await control(context, "STOP")
        # Removes the file, and the credential with it.
        await context.middleware.call("etc.generate", ETC_GROUP)
        return

    if not (await context.call2(context.s.service.get_state, SERVICE)).running:
        # Starting the service writes the configuration.
        await control(context, "START")
        return

    current = await context.middleware.run_in_thread(read_restart_settings)
    await context.middleware.call("etc.generate", ETC_GROUP)
    updated = await context.middleware.run_in_thread(read_restart_settings)
    if updated is None:
        # Registration or the active controller may have changed during generation.
        await control(context, "STOP")
    elif current != updated:
        await control(context, "RESTART")


def schedule_sync(middleware: Middleware) -> None:
    middleware.create_task(middleware.call2(middleware.services.tn_connect.connectd_sync))


async def on_tnc_config_change(middleware: Middleware, event_type: str, args: dict[str, typing.Any]) -> None:
    schedule_sync(middleware)
