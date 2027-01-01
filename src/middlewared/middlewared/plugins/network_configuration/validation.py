from __future__ import annotations

import ipaddress
from typing import TYPE_CHECKING, Any, Literal

from middlewared.api.base import dump
from middlewared.service import ValidationErrors
from middlewared.utils import are_indices_in_consecutive_order

if TYPE_CHECKING:
    from middlewared.api.current import NetworkConfigurationUpdate
    from middlewared.service import ServiceContext


def validate_nameservers(verrors: ValidationErrors, data: dict[str, Any], schema: str) -> None:
    ns_ints = []
    for ns, ns_value in filter(lambda x: x[0].startswith("nameserver") and x[1], data.items()):
        _schema = f"{schema}.{ns}"
        ns_ints.append(int(ns[-1]))
        try:
            nameserver_ip = ipaddress.ip_address(ns_value)
        except ValueError as e:
            verrors.add(_schema, str(e))
        else:
            if nameserver_ip.is_loopback:
                verrors.add(_schema, "Loopback is not a valid nameserver")
            elif nameserver_ip.is_unspecified:
                verrors.add(_schema, "Unspecified addresses are not valid as nameservers")
            elif nameserver_ip.version == 4:
                if ns_value == "255.255.255.255":
                    verrors.add(_schema, "This is not a valid nameserver address")
                elif ns_value.startswith("169.254"):
                    verrors.add(_schema, "169.254/16 subnet is not valid for nameserver")

    if not are_indices_in_consecutive_order(ns_ints):
        verrors.add(
            f"{schema}.nameserver",
            "When providing nameservers, they must be provided in consecutive order "
            "(i.e. nameserver1, nameserver2, nameserver3)",
        )


async def validate_gateways(
    context: ServiceContext, verrors: ValidationErrors, data: dict[str, Any], schema: str
) -> None:
    gateways: tuple[tuple[str, Literal[4, 6]], ...] = (("ipv4gateway", 4), ("ipv6gateway", 6))
    for field, ipv in gateways:
        gateway_value = data.get(field)
        if gateway_value and not await context.call2(context.s.route.gateway_is_reachable, gateway_value, ipv):
            verrors.add(f"{schema}.{field}", f"Gateway {gateway_value} is unreachable")


async def validate_general_settings(
    context: ServiceContext, data: NetworkConfigurationUpdate, schema: str
) -> ValidationErrors:
    """Returns the validation errors for the fields that `data` sets.
    It does not check the fields that `data` leaves undefined.
    """
    verrors = ValidationErrors()
    update = dump(data)

    validate_nameservers(verrors, update, schema)
    await validate_gateways(context, verrors, update, schema)

    if len(update.get("domains", [])) > 5:
        verrors.add(f"{schema}.domains", "No more than 5 additional domains are allowed")

    return verrors
