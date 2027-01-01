from __future__ import annotations

from collections import defaultdict
from typing import TYPE_CHECKING, Any

from middlewared.api.base import dump, validate
from middlewared.api.current import DiskDetails, DiskDetailsEntry, DiskDetailsUsedUnused, DiskEntry, QueryOptions
from middlewared.service_exception import ValidationErrors
from middlewared.utils.disks import dev_to_ident

if TYPE_CHECKING:
    from middlewared.service import ServiceContext


async def get_exported_disks(context: ServiceContext, info: Any, disks: set[str] | None = None) -> set[str]:
    if disks is None:
        disks = set()
    if isinstance(info, dict):
        path = info.get("path")
        if path and path.startswith("/dev/"):
            path = path.removeprefix("/dev/")
            if disk := await context.call2(context.s.disk.label_to_disk, path):
                disks.add(disk)

        for key in info:
            await get_exported_disks(context, info[key], disks)
    elif isinstance(info, list):
        for entry in info:
            await get_exported_disks(context, entry, disks)

    return disks


async def details_impl(context: ServiceContext, join_partitions: bool) -> DiskDetailsUsedUnused:
    db_disks: dict[str, DiskEntry] = {}
    if await context.middleware.call("system.sed_enabled"):
        db_disks = {
            disk.name: disk
            for disk in await context.call2(context.s.disk.query, [], QueryOptions(extra={"sed_status": True}))
        }
    in_use_disks_imported: dict[str, str] = {}
    for in_use_disk, info in (await context.call2(context.s.zpool.status, None, True))["disks"].items():
        in_use_disks_imported[in_use_disk] = info["pool_name"]

    in_use_disks_exported: dict[str, str] = {}
    for i in await context.middleware.call("zfs.pool.find_import"):
        for in_use_disk in await get_exported_disks(context, i["groups"]):
            in_use_disks_exported[in_use_disk] = i["name"]

    enc_info: dict[str, tuple[int, int]] = {}
    for enc in await context.middleware.call("enclosure2.query"):
        for slot, info in filter(lambda x: x[1], enc["elements"]["Array Device Slot"].items()):
            enc_info[info["dev"]] = (int(slot), enc["id"])

    used: list[dict[str, Any]] = []
    unused: list[dict[str, Any]] = []
    serial_to_disk: dict[tuple[str, str | None], list[dict[str, Any]]] = defaultdict(list)
    sys_disks = await context.call2(context.s.device.get_disks)
    for dname, sys_disk in sys_disks.items():
        if not sys_disk.size:
            # seen on an internal system during QA. The disk had actually been spun down
            # by OS because it had so many errors so the size was an empty string in our db
            # SMART data reported the following for the disk: "device is NOT READY (e.g. spun down, busy)"
            continue

        i = dump(sys_disk)
        i["identifier"] = dev_to_ident(dname, sys_disks)
        i["enclosure_slot"] = enc_info.get(dname, ())
        serial_to_disk[(i["serial"], i["lunid"])].append(i)

        # add enclosure information
        i["enclosure"] = {}
        if enc := i.pop("enclosure_slot"):
            i["enclosure"].update({"drive_bay_number": enc[0], "id": enc[1]})

        # query partitions for the disk(s) if requested
        i["partitions"] = []
        if join_partitions:
            i["partitions"] = [
                dump(partition) for partition in await context.call2(context.s.disk.list_partitions, i["name"])
            ]

        i.update({"sed": None, "sed_status": None, "sed_min_password_length": None})
        if db_disk := db_disks.get(i["name"]):  # Should always be there but better safe then sorry
            i.update(
                {
                    "sed": db_disk.sed,
                    "sed_status": db_disk.sed_status,
                    "sed_min_password_length": db_disk.sed_min_password_length,
                }
            )

        # TODO: UI needs to remove dependency on `devname` since `name` is sufficient
        i["devname"] = i["name"]
        try:
            i["size"] = int(i["size"])
        except ValueError:
            i["size"] = None

        # disk is "technically" not "in use" but the zpool is exported
        # and can be imported so the disk would be "in use" if the zpool
        # was imported so we'll mark this disk specially so that end-user
        # can be warned appropriately
        i["exported_zpool"] = in_use_disks_exported.get(dname)

        # disk is in use by a zpool that is currently imported
        i["imported_zpool"] = in_use_disks_imported.get(dname)

        if any(
            (
                i["imported_zpool"] is not None,
                i["exported_zpool"] is not None,
            )
        ):
            used.append(i)
        else:
            unused.append(i)

    for i in used + unused:
        # need to add a `duplicate_serial` key so that webUI can give an appropriate warning to end-user
        # about disks with duplicate serial numbers (I'm looking at you USB "disks")
        i["duplicate_serial"] = [j["name"] for j in serial_to_disk[(i["serial"], i["lunid"])] if j["name"] != i["name"]]

    return DiskDetailsUsedUnused(
        used=[validate(DiskDetailsEntry, i) for i in used],
        unused=[validate(DiskDetailsEntry, i) for i in unused],
    )


async def details(context: ServiceContext, data: DiskDetails) -> list[DiskDetailsEntry] | DiskDetailsUsedUnused:
    results = await details_impl(context, data.join_partitions)
    if data.type == "USED":
        return results.used
    if data.type == "UNUSED":
        return results.unused
    return results


async def get_reserved(context: ServiceContext) -> list[str]:
    pool_disks: list[str] = await context.middleware.call("pool.get_disks")
    return await context.call2(context.s.boot.get_disks) + pool_disks


async def check_disks_availability(
    context: ServiceContext,
    disks: list[str],
    allow_duplicate_serials: bool,
) -> ValidationErrors:
    verrors = ValidationErrors()
    disks_cache: dict[str, tuple[str | None, str | None]] = {}
    for i in await context.call2(context.s.disk.get_disks):
        disks_cache[i.name] = (i.serial, i.lunid)

    disks_set = set(disks)
    disks_not_in_cache = disks_set - set(disks_cache.keys())
    if disks_not_in_cache:
        verrors.add("topology", f"The following disks were not found in system: {','.join(disks_not_in_cache)}.")

    disks_reserved = await context.call2(context.s.disk.get_reserved)
    already_used = disks_set - (disks_set - set(disks_reserved))
    if already_used:
        verrors.add("topology", f"The following disks are already in use: {','.join(already_used)}.")

    if not allow_duplicate_serials and not verrors:
        serial_to_disk: dict[tuple[str | None, str | None], set[str]] = defaultdict(set)
        for disk in disks:
            serial_to_disk[disks_cache[disk]].add(disk)
        for reserved_disk in disks_reserved:
            reserved_disk_cache = disks_cache.get(reserved_disk)
            if not reserved_disk_cache:
                continue

            serial_to_disk[reserved_disk_cache].add(reserved_disk)

        if duplicate_serials := {
            serial
            for serial, serial_disks in serial_to_disk.items()
            if len(serial_disks) > 1 and disks_set & serial_disks
        }:
            error = ", ".join(
                map(lambda serial: f"{serial[0]!r} ({', '.join(sorted(serial_to_disk[serial]))})", duplicate_serials)
            )
            verrors.add("topology", f"Disks have duplicate serial numbers: {error}.")

    return verrors
