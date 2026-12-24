import json
from typing import TYPE_CHECKING

from truenas_os_pyutils.io import atomic_write

from middlewared.plugins.service.services.dbus_router import system_dbus

if TYPE_CHECKING:
    from middlewared.main import Middleware
    from middlewared.plugins.etc import EtcService


async def render(service: 'EtcService', middleware: 'Middleware') -> None:
    services_enabled = {}
    for row in await middleware.call("datastore.query", "services.services", [], {"prefix": "srv_"}):
        enabled_units = await middleware.call2(middleware.services.service.systemd_enabled_units, row["service"])
        for unit in await middleware.call2(middleware.services.service.systemd_units, row["service"]):
            services_enabled[unit] = row["enable"] and unit in enabled_units

    for unit, enable in services_enabled.items():
        state = await system_dbus.get_unit_file_state(unit)
        if state not in ("enabled", "disabled"):
            middleware.logger.warning(
                "Unexpected unit file state %r for %s", state, unit
            )
            continue

        is_enabled = state == "enabled"
        if enable != is_enabled:
            await system_dbus.set_unit_file_state(unit, enable)

    # Write out a user enabled services to json file which shows which services user has enabled/disabled
    with atomic_write('/data/user-services.json', 'w', perms=0o600) as f:
        f.write(json.dumps(services_enabled))
