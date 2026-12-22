from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from middlewared.api.current import DiskEntry
from middlewared.utils import run
from middlewared.utils.hardware import get_hardware_class

if TYPE_CHECKING:
    from middlewared.service import ServiceContext


def configure_power_management(context: ServiceContext) -> None:
    if get_hardware_class().is_appliance:
        return

    for disk in context.call_sync2(context.s.disk.query):
        context.call_sync2(context.s.disk.power_management, disk.name, disk)


async def power_management(context: ServiceContext, dev: str, disk: DiskEntry | None = None) -> None:
    if disk is None:
        disks = await context.call2(context.s.disk.query, [["name", "=", dev]])
        if not disks:
            return
        disk = disks[0]

    if disk.advpowermgmt == "DISABLED":
        level = "255"
    else:
        level = disk.advpowermgmt
    context.create_task(run("hdparm", "-B", level, f"/dev/{dev}", check=False))

    if disk.hddstandby == "ALWAYS ON":
        idle = 0
    elif int(disk.hddstandby) <= 20:
        # Values from 1 to 240 specify multiples of 5 seconds
        idle = int(disk.hddstandby) * 60 // 5
    else:
        # values from 241 to 251 specify multiples of 30 minutes.
        idle = 240 + int(disk.hddstandby) // 30

    async def hdparm_idle() -> None:
        # We wait a minute before applying idle because its likely happening during system boot
        # or some activity is happening very soon.
        await asyncio.sleep(60)
        context.create_task(run("hdparm", "-S", str(idle), f"/dev/{dev}", check=False))

    context.create_task(hdparm_idle())
