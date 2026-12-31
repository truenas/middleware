from __future__ import annotations

from typing import TYPE_CHECKING, Any

from middlewared.api.base import BaseModel
from middlewared.api.current import DiskEntry, QueryOptions, ZpoolListOptions
from middlewared.service_exception import MatchNotFound
from middlewared.utils.zfs.event import ZfsConfigSyncEvent, ZfsEvent

if TYPE_CHECKING:
    from middlewared.main import Middleware
    from middlewared.service import ServiceContext


class DiskDiskByZfsGuidArgs(BaseModel):
    guid: str


class DiskDiskByZfsGuidResult(BaseModel):
    result: DiskEntry | None


async def disk_by_zfs_guid(context: ServiceContext, guid: str) -> DiskEntry | None:
    """Return the disk with the given ZFS guid.

    The database may hold several disks with the same GUID. An `expiretime` of `None` marks the disk that is
    present now. A removed disk carries the time at which it expires, and the latest of them wins.
    """
    disk = None

    disks_with_zfs_guid = await context.call2(
        context.s.disk.query,
        [["zfs_guid", "=", guid]],
        QueryOptions(extra={"include_expired": True}),
    )

    for entry in disks_with_zfs_guid:
        if entry.expiretime is None:
            return entry

        if disk is None or disk.expiretime is None or entry.expiretime > disk.expiretime:
            disk = entry

    return disk


async def sync_all_zfs_guid(context: ServiceContext) -> None:
    boot_pool = await context.call2(context.s.boot.pool_name)
    for pool in await context.call2(context.s.zpool.list_impl, ZpoolListOptions(topology=True)):
        if pool["name"] == boot_pool:
            continue
        try:
            await sync_zfs_guid(
                context,
                {**pool, "topology": await context.middleware.call("pool.transform_topology", pool["topology"])},
            )
        except Exception:
            context.logger.error("Error running sync_zfs_guid for pool %r", pool["name"])


async def sync_zfs_guid(context: ServiceContext, pool_id_or_pool: dict[str, Any] | str | int) -> None:
    if isinstance(pool_id_or_pool, dict):
        pool = pool_id_or_pool
        topology = pool_id_or_pool["topology"]
    elif isinstance(pool_id_or_pool, str):
        results = await context.call2(
            context.s.zpool.list_impl, ZpoolListOptions(pool_names=[pool_id_or_pool], topology=True)
        )
        if not results:
            raise MatchNotFound()
        pool = results[0]
        topology = await context.middleware.call("pool.transform_topology", pool["topology"])
    else:
        pool = await context.middleware.call("pool.get_instance", pool_id_or_pool)
        topology = pool["topology"]

    if topology is None:
        return

    disk_to_guid, guid_to_disk = dict(), dict()
    for vdev in await context.middleware.call("pool.flatten_topology", topology):
        if vdev["type"] == "DISK":
            if vdev["disk"] is not None:
                disk_to_guid[vdev["disk"]] = vdev["guid"]
                guid_to_disk[vdev["guid"]] = vdev["disk"]
            else:
                context.logger.debug("Pool %r vdev %r disk is None", pool["name"], vdev["guid"])

    events = set()
    for disk in await context.call2(context.s.disk.query, [], QueryOptions(extra={"include_expired": True})):
        guid = disk_to_guid.get(disk.devname)
        if guid is not None and guid != disk.zfs_guid:
            if not disk.expiretime:
                context.logger.debug(
                    "Setting disk %r (%r) zfs_guid %r",
                    disk.identifier,
                    disk.devname,
                    guid,
                )
                events.add(disk.identifier)
                await context.middleware.call(
                    "datastore.update",
                    "storage.disk",
                    disk.identifier,
                    {"zfs_guid": guid},
                    {"prefix": "disk_", "send_events": False},
                )
        elif disk.zfs_guid:
            devname = guid_to_disk.get(disk.zfs_guid)
            if devname is not None and devname != disk.devname:
                context.logger.debug(
                    "Removing disk %r (%r) zfs_guid %r as %r has it",
                    disk.identifier,
                    disk.devname,
                    disk.zfs_guid,
                    devname,
                )
                events.add(disk.identifier)
                await context.middleware.call(
                    "datastore.update",
                    "storage.disk",
                    disk.identifier,
                    {"zfs_guid": None},
                    {"prefix": "disk_", "send_events": False},
                )

    if events:
        disks = {i.identifier: i for i in await context.call2(context.s.disk.query)}
        for event in events:
            if event in disks:
                context.middleware.send_event("disk.query", "CHANGED", id=event, fields=disks[event].model_dump())


async def zfs_events_hook(middleware: Middleware, event: ZfsEvent) -> None:
    if isinstance(event, ZfsConfigSyncEvent):
        try:
            await middleware.call2(middleware.services.disk.sync_zfs_guid, event.pool)
        except MatchNotFound:
            pass


async def pool_post_create_or_update_hook(middleware: Middleware, pool: dict[str, Any]) -> None:
    await middleware.call2(middleware.services.disk.sync_zfs_guid, pool)
