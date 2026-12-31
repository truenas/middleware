from __future__ import annotations

from truenas_pynetif.utils import INTERNAL_INTERFACES

from middlewared.service import ServiceContext


def bmc_shared_interfaces(chassis_hardware: str) -> list[str]:
    """Return the interfaces that the system shares with its BMC."""
    # The eno1 interface needs to be masked on the f-series platform because
    # this interface is shared with the BMC. Details for why this is done
    # can be obtained from platform team.
    return ["eno1"] if chassis_hardware.startswith("TRUENAS-F") else []


async def internal_interfaces(ctx: ServiceContext) -> list[str]:
    result = list(INTERNAL_INTERFACES)
    result.extend(await ctx.middleware.call("failover.internal_interface.detect"))
    result.extend(await ctx.middleware.call("rdma.interface.internal_interfaces"))
    result.extend(bmc_shared_interfaces(await ctx.call2(ctx.s.truenas.get_chassis_hardware)))

    return result + await ctx.call2(ctx.s.docker.network.interfaces_mapping)
