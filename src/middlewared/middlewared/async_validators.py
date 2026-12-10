from __future__ import annotations

import asyncio
import ipaddress
import socket
from typing import TYPE_CHECKING

from middlewared.utils.path import check_path_resides_within_volume_sync

if TYPE_CHECKING:
    from middlewared.main import Middleware
    from middlewared.service_exception import ValidationErrors


async def check_path_resides_within_volume(
    verrors: ValidationErrors, middleware: Middleware, schema_name: str, path: str, must_be_dir: bool = False
) -> None:
    """
    async wrapper around synchronous general-purpose path validation function
    """
    vol_names = [vol["vol_name"] for vol in await middleware.call("datastore.query", "storage.volume")]
    return await middleware.run_in_thread(
        check_path_resides_within_volume_sync,
        verrors, schema_name, path, vol_names, must_be_dir
    )


async def resolve_hostname(
    middleware: Middleware, verrors: ValidationErrors, name: str, hostname: str
) -> None:

    def resolve_host_name_thread(hostname: str) -> str | bool:
        try:
            try:
                ipaddress.ip_address(hostname)
                return hostname
            except ValueError:
                return socket.gethostbyname(hostname)
        except Exception:
            return False

    try:
        aw = middleware.create_task(middleware.run_in_thread(resolve_host_name_thread, hostname))
        result = await asyncio.wait_for(aw, timeout=5)
    except TimeoutError:
        result = False

    if not result:
        verrors.add(
            name,
            "Couldn't resolve hostname"
        )


async def validate_country(
    middleware: Middleware, country_name: str, verrors: ValidationErrors, v_field_name: str
) -> None:
    if country_name not in (await middleware.call2(middleware.services.system.general.country_choices)):
        verrors.add(
            v_field_name,
            f'{country_name} not in countries recognized by the system'
        )


async def validate_port(
    middleware: Middleware, schema: str, port: int, whitelist_namespace: str | None = None, bind_ip: str = '0.0.0.0'
) -> ValidationErrors:
    verrors: ValidationErrors = await middleware.call(
        'port.validate_port', schema, port, bind_ip, whitelist_namespace,
    )
    return verrors
