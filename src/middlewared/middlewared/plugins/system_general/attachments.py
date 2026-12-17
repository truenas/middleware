from __future__ import annotations

from typing import TYPE_CHECKING, Any

from middlewared.common.ports import ServicePortDelegate

if TYPE_CHECKING:
    from middlewared.main import Middleware


class SystemGeneralServicePortDelegate(ServicePortDelegate):
    bind_address_field = "ui_address"
    name = "webui"
    namespace = "system.general"
    port_fields = ["ui_port", "ui_httpsport"]
    title = "WebUI Service"

    async def get_ports_internal(self) -> list[tuple[str, int]]:
        await self.basic_checks()
        config = await self.config()
        ports = []
        bind_addresses = bind_addresses_of(config)
        for k in filter(lambda k: config.get(k), self.port_fields):
            for bindip in bind_addresses:
                ports.append((bindip, config[k]))

        return ports


def bind_addresses_of(config: dict[str, Any]) -> list[str]:
    addresses = []
    for wildcard_ip, address_field in (
        ("0.0.0.0", "ui_address"),
        ("::", "ui_v6address"),
    ):
        if config[address_field] and wildcard_ip not in config[address_field]:
            addresses.extend(config[address_field])
        else:
            addresses.append(wildcard_ip)

    return addresses


async def setup(middleware: Middleware) -> None:
    await middleware.call2(
        middleware.services.port.register_attachment_delegate,
        SystemGeneralServicePortDelegate(middleware),
    )
