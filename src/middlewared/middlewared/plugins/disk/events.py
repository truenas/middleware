from __future__ import annotations

from typing import TYPE_CHECKING, Any

from truenas_pydisk.info import is_disk

if TYPE_CHECKING:
    from middlewared.main import Middleware


async def added_disk(middleware: Middleware, disk_name: str) -> None:
    await middleware.call2(middleware.services.disk.sync, disk_name)
    await middleware.call2(middleware.services.disk.sed_unlock_impl, disk_name)
    if await middleware.call("failover.status") == "MASTER":
        for i in await middleware.call2(middleware.services.disk.get_disks, [disk_name]):
            try:
                await middleware.call(
                    "failover.call_remote", "disk.retaste", [[i.serial]], {"raise_connect_error": False}
                )
            except Exception:
                middleware.logger.exception("Unexpected failure retasting disk on standby")


async def change_disk(middleware: Middleware, disk_name: str) -> None:
    await middleware.call2(middleware.services.disk.sync_size_if_changed, disk_name)


async def remove_disk(middleware: Middleware, disk_name: str) -> None:
    await (await middleware.call2(middleware.services.disk.sync_all)).wait()


def should_ignore(data: dict[str, Any]) -> bool:
    return data.get("SUBSYSTEM") != "block" or data.get("DEVTYPE") != "disk" or not is_disk(data["SYS_NAME"])


async def udev_block_devices_hook(middleware: Middleware, data: dict[str, Any]) -> None:
    if should_ignore(data):
        return

    if data["ACTION"] == "add":
        await added_disk(middleware, data["SYS_NAME"])
    elif data["ACTION"] == "remove":
        await remove_disk(middleware, data["SYS_NAME"])
    elif data["ACTION"] == "change":
        await change_disk(middleware, data["SYS_NAME"])
