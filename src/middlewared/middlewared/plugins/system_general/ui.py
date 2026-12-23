from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from middlewared.api.current import InterfaceIPInUseOptions
from middlewared.plugins.truenas_connect.utils import TNC_CERT_PREFIX
from middlewared.service import CallError

if TYPE_CHECKING:
    from middlewared.service import ServiceContext


async def ui_address_choices(context: ServiceContext) -> dict[str, str]:
    return {
        d.address: d.address
        for d in await context.call2(
            context.s.interface.ip_in_use,
            InterfaceIPInUseOptions(ipv4=True, ipv6=False, any=True, static=True),
        )
    }


async def ui_v6address_choices(context: ServiceContext) -> dict[str, str]:
    return {
        d.address: d.address
        for d in await context.call2(
            context.s.interface.ip_in_use,
            InterfaceIPInUseOptions(ipv4=False, ipv6=True, any=True, static=True),
        )
    }


async def ui_certificate_choices(context: ServiceContext) -> dict[int, str]:
    return {
        i.id: i.name
        for i in await context.call2(
            context.s.certificate.query,
            [
                ("cert_type_CSR", "=", False),
                ("cert_type_CA", "=", False),
                ("name", "!^", TNC_CERT_PREFIX),
            ],
        )
    }


def schedule_ui_restart(context: ServiceContext, delay: int) -> None:
    asyncio.get_event_loop().call_later(
        delay,
        lambda: context.create_task(context.call2(context.s.service.control, "RESTART", "http")),
    )


async def local_url(context: ServiceContext) -> str:
    config = await context.call2(context.s.system.general.config)
    if config.ui_certificate.get_secret_value():
        protocol = "https"
        port = config.ui_httpsport
    else:
        protocol = "http"
        port = config.ui_port

    if "0.0.0.0" in config.ui_address or "127.0.0.1" in config.ui_address:
        hosts = ["127.0.0.1"]
    else:
        hosts = config.ui_address

    errors = []
    for host in hosts:
        try:
            reader, writer = await asyncio.wait_for(
                context.create_task(asyncio.open_connection(host, port=port)),
                timeout=5,
            )
            writer.close()

            return f"{protocol}://{host}:{port}"

        except Exception as e:
            errors.append(f"{host}: {e}")

    raise CallError("Unable to connect to any of the specified UI addresses:\n" + "\n".join(errors))


async def get_ui_urls(context: ServiceContext) -> list[str]:
    config = await context.call2(context.s.system.general.config)
    options = InterfaceIPInUseOptions()
    if await context.middleware.call("failover.licensed"):
        options = InterfaceIPInUseOptions(static=True)

    http_port = config.ui_port

    https_port = None
    if config.ui_certificate.get_secret_value():
        https_port = config.ui_httpsport

    all_ip4 = "0.0.0.0" in config.ui_address
    all_ip6 = "::" in config.ui_v6address

    urls = set()
    for i in await context.call2(context.s.interface.ip_in_use, options):
        if i.type == "INET":
            host = i.address
        else:
            host = f"[{i.address}]"

        http_url = f"http://{host}"
        if http_port != 80:
            http_url += f":{http_port}"

        https_url = None
        if https_port is not None:
            https_url = f"https://{host}"
            if https_port != 443:
                https_url += f":{https_port}"

        if (
            (i.type == "INET" and all_ip4)
            or (i.type == "INET6" and all_ip6)
            or i.address in config.ui_address
            or i.address in config.ui_v6address
        ):
            urls.add(http_url)
            if https_url:
                urls.add(https_url)

    return sorted(urls)
