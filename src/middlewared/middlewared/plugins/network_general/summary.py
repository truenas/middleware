from __future__ import annotations

from collections import defaultdict
from typing import TYPE_CHECKING

from middlewared.api.base import validate
from middlewared.api.current import NetworkGeneralSummary, NetworkGeneralSummaryIP, QueryOptions

if TYPE_CHECKING:
    from middlewared.service import ServiceContext


async def summary(context: ServiceContext) -> NetworkGeneralSummary:
    ips: defaultdict[str, defaultdict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    for iface in await context.call2(context.s.interface.query):
        for alias in iface.state.aliases:
            if alias.type == "INET":
                key = "IPV4"
            elif alias.type == "INET6":
                key = "IPV6"
            else:
                continue
            ips[iface.name][key].append(f"{alias.address}/{alias.netmask}")

    default_routes: dict[str, None] = {}
    for route in await context.call2(
        context.s.route.system_routes, [("netmask", "in", ["0.0.0.0", "::"])], QueryOptions()
    ):
        # IPv6 link-local routes have no gateway. Only return a gateway when there is one.
        if route.gateway:
            default_routes[str(route.gateway)] = None

    nameservers: dict[str, None] = {}
    for ns in await context.middleware.call("dns.query"):
        nameservers[ns["nameserver"]] = None

    return NetworkGeneralSummary(
        ips={name: validate(NetworkGeneralSummaryIP, addresses) for name, addresses in ips.items()},
        default_routes=list(default_routes),
        nameservers=list(nameservers),
    )
