"""truenas-connectd, the daemon on the NAS for what TrueNAS Connect does here, starting with remote access.

Middleware writes its configuration, /etc/truenas-connectd/config.toml, and runs it while TrueNAS Connect is
configured. Otherwise it stops the daemon and removes the file, which holds the registration credential.
"""

from __future__ import annotations

import asyncio
import logging
import typing
import urllib.parse

from truenas_connect_utils.config import get_account_id_and_system_id

from .internal import config_internal
from .utils import CONFIGURED_TNC_STATES

if typing.TYPE_CHECKING:
    from middlewared.api.current import SystemGeneralEntry
    from middlewared.main import Middleware
    from middlewared.service import ServiceContext


logger = logging.getLogger("truenas_connect")

SERVICE = "truenas_connectd"
ETC_GROUP = "truenas_connectd"
CONFIG_PATH = "/etc/truenas-connectd/config.toml"
CREDENTIAL_KEY = "registration_credential"
sync_lock = asyncio.Lock()


def toml_string(value: str) -> str:
    """`value` as a TOML basic string."""
    escaped = []
    for char in value:
        if char in '"\\':
            escaped.append("\\" + char)
        elif ord(char) < 0x20 or ord(char) == 0x7F:
            escaped.append(f"\\u{ord(char):04x}")
        else:
            escaped.append(char)

    return '"' + "".join(escaped) + '"'


def signalling_url(api_base_url: str) -> str:
    """Connect's signalling endpoint for the NAS: the API's host over wss://, at /v1/nas."""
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


def render_config(tnc_config: dict[str, typing.Any], general: SystemGeneralEntry) -> str | None:
    """The daemon's config.toml, or None when the daemon should not run."""
    creds = get_account_id_and_system_id(tnc_config)
    if not should_run(tnc_config) or creds is None:
        return None

    api_base_url = str(tnc_config["api_base_url"])
    lines = [
        "# Written by middleware from the TrueNAS Connect configuration. Changes made here are lost.",
        f"signalling_url = {toml_string(signalling_url(api_base_url))}",
        f"system_id = {toml_string(str(creds['system_id']))}",
        f"{CREDENTIAL_KEY} = {toml_string(tnc_config['jwt_token'])}",
        f"bridge_url = {toml_string(bridge_url(general))}",
        f"turn_hosts = [{', '.join(toml_string(host) for host in turn_hosts(api_base_url))}]",
    ]
    return "\n".join(lines) + "\n"


def without_credential(config: str | None) -> list[str] | None:
    """`config` without its credential line: the daemon reads a changed credential again by itself."""
    if config is None:
        return None

    return [line for line in config.splitlines() if not line.startswith(f"{CREDENTIAL_KEY} ")]


def read_config() -> str | None:
    try:
        with open(CONFIG_PATH) as f:
            return f.read()
    except FileNotFoundError:
        return None


async def connectd_config_impl(context: ServiceContext) -> str | None:
    if not await context.middleware.call("failover.is_single_master_node"):
        return None

    general = await context.call2(context.s.system.general.config)
    return render_config(await config_internal(context), general)


async def control(context: ServiceContext, verb: typing.Literal["START", "STOP", "RESTART"]) -> None:
    job = await context.call2(context.s.service.control, verb, SERVICE)
    if not await job.wait(raise_error=True):
        logger.warning("truenas-connectd: %s failed", verb.lower())


async def connectd_sync_impl(context: ServiceContext) -> None:
    """Make the daemon and its configuration follow TrueNAS Connect: run it while TrueNAS Connect is configured, with
    an up-to-date configuration, and stop it and remove the configuration otherwise."""
    async with sync_lock:
        try:
            await sync(context)
        except Exception:
            logger.error("Failed to bring truenas-connectd in line with TrueNAS Connect", exc_info=True)


async def sync(context: ServiceContext) -> None:
    running = (await context.call2(context.s.service.get_state, SERVICE)).running
    wanted = await connectd_config_impl(context)
    if wanted is None:
        if running:
            await control(context, "STOP")
        # Removes the file, and the credential with it.
        await context.middleware.call("etc.generate", ETC_GROUP)
        return

    if not running:
        # Starting the service writes the configuration.
        await control(context, "START")
        return

    current = await context.middleware.run_in_thread(read_config)
    await context.middleware.call("etc.generate", ETC_GROUP)
    if without_credential(current) != without_credential(wanted):
        await control(context, "RESTART")


def schedule_sync(middleware: Middleware) -> None:
    middleware.create_task(middleware.call2(middleware.services.tn_connect.connectd_sync))


async def on_tnc_config_change(middleware: Middleware, event_type: str, args: dict[str, typing.Any]) -> None:
    schedule_sync(middleware)


async def on_general_config_update(middleware: Middleware, *args: typing.Any, **kwargs: typing.Any) -> None:
    # The web UI's ports and addresses decide bridge_url.
    schedule_sync(middleware)
