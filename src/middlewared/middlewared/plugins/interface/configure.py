from __future__ import annotations

from middlewared.service import ServiceContext

from .pending import get_datastores


async def get_configured_interfaces(ctx: ServiceContext) -> list[str]:
    """Return the names of the configured interfaces.

    The result includes the members and parents of the configured higher-order interfaces.
    """
    ds = await get_datastores(ctx)
    result = set(i["int_interface"] for i in ds["interfaces"])
    for bridge in ds["bridge"]:
        result.update(bridge["members"])
    for vlan in ds["vlan"]:
        result.add(vlan["vlan_pint"])
    for lag in ds["laggmembers"]:
        result.add(lag["lagg_physnic"])
    return list(result)
