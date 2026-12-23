from __future__ import annotations

from datetime import timedelta
import re
from typing import TYPE_CHECKING, Any

from middlewared.alert.source.dif_formatted_disks import DifFormattedAlert
from middlewared.api.base import BaseModel
from middlewared.api.current import DeviceDisk
from middlewared.utils.disks import dev_to_ident, get_disks_with_identifiers
from middlewared.utils.time_utils import utc_now

if TYPE_CHECKING:
    from middlewared.job import Job
    from middlewared.service import ServiceContext

RE_IDENT = re.compile(r"^\{(?P<type>.+?)\}(?P<value>.+)$")
DISK_EXPIRECACHE_DAYS = 7


class DiskSyncAllOptions(BaseModel):
    zfs_guid: bool = False
    """Also synchronize the ZFS GUID of every disk."""


class DiskSyncAllArgs(BaseModel):
    opts: DiskSyncAllOptions = DiskSyncAllOptions()


class DiskSyncAllResult(BaseModel):
    result: str | None


def device_to_identifier(name: str, disks: dict[str, DeviceDisk]) -> str:
    """Return the identifier of the disk device `name`, for example `{serial_lunid}XXX_1`.

    `disks` is the result of `device.get_disks`.
    """
    return get_disks_with_identifiers([name], disks).get(name, "")


async def sync(context: ServiceContext, name: str) -> None:
    if await context.middleware.call("failover.licensed"):
        if await context.middleware.call("failover.status") == "BACKUP":
            return

    disks = await context.call2(context.s.device.get_disks)
    # Abort if the disk is not recognized as an available disk
    if name not in disks:
        return
    ident = await context.call2(context.s.disk.device_to_identifier, name, disks)
    qs = await context.middleware.call(
        "datastore.query", "storage.disk", [("disk_identifier", "=", ident)], {"order_by": ["disk_expiretime"]}
    )
    if ident and qs:
        disk = qs[0]
        new = False
    else:
        new = True
        qs = await context.middleware.call("datastore.query", "storage.disk", [("disk_name", "=", name)])
        for i in qs:
            i["disk_expiretime"] = utc_now() + timedelta(days=DISK_EXPIRECACHE_DAYS)
            await context.middleware.call("datastore.update", "storage.disk", i["disk_identifier"], i)
        disk = {"disk_identifier": ident}

    disk.update({"disk_name": name, "disk_expiretime": None})

    map_device_disk_to_db(disk, disks[name])

    if await context.middleware.call("system.sed_enabled") and (new or disk.get("disk_sed") is None):
        # If system is enterprise, we would like to make sure SED status is correctly reflected
        disk["disk_sed"] = await context.call2(context.s.disk.is_sed, name)

    if not new:
        await context.middleware.call("datastore.update", "storage.disk", disk["disk_identifier"], disk)
    else:
        disk["disk_identifier"] = await context.middleware.call("datastore.insert", "storage.disk", disk)

    if disks[name].dif:
        await context.call2(context.s.alert.oneshot_create, DifFormattedAlert(name))
    else:
        await context.call2(context.s.alert.oneshot_delete, "DifFormatted", None)

    await context.call2(context.s.disk.restart_services_after_sync)


def log_disk_info(context: ServiceContext, sys_disks: dict[str, DeviceDisk]) -> int:
    number_of_disks = len(sys_disks)
    if number_of_disks <= 25:
        # output logging information to middlewared.log in case we sync disks
        # when not all the disks have been resolved
        log_info = {name: {"lunid": disk.lunid, "serial": disk.serial} for name, disk in sys_disks.items()}
        context.logger.info("Found disks: %r", log_info)
    else:
        context.logger.info("Found %d disks", number_of_disks)

    return number_of_disks


def ident_to_dev(ident: str | None, sys_disks: dict[str, DeviceDisk]) -> str | None:
    if not ident or not (search := RE_IDENT.search(ident)):
        return None

    tp = search.group("type")
    value = search.group("value")
    mapping = {"uuid": "uuid", "devicename": "name", "serial_lunid": "serial_lunid", "serial": "serial"}
    if tp not in mapping:
        return None

    for disk, info in sys_disks.items():
        if tp == "uuid":
            for part in filter(lambda x: x.partition_uuid == value, info.parts):
                return part.disk
        elif getattr(info, mapping[tp]) == value:
            return disk

    return None


def disk_changed(disk: dict[str, Any], original_disk: dict[str, Any]) -> bool:
    # storage_disk.disk_size is a string
    size = disk.get("disk_size")
    if size is not None:
        size = str(size)
    return dict(disk, disk_size=size) != original_disk


def map_device_disk_to_db(db_disk: dict[str, Any], disk: DeviceDisk) -> None:
    db_disk.update(
        {
            "disk_serial": disk.serial,
            "disk_lunid": disk.lunid,
            "disk_rotationrate": disk.rotationrate,
            "disk_type": disk.type,
            "disk_subsystem": disk.subsystem,
            "disk_number": disk.number,
            "disk_model": disk.model,
            "disk_bus": disk.bus,
        }
    )
    if disk.size:
        db_disk["disk_size"] = disk.size


def sync_all(context: ServiceContext, job: Job, opts: DiskSyncAllOptions) -> str | None:
    # Skip sync disks on standby node
    licensed = context.middleware.call_sync("failover.licensed")
    status = None
    if licensed:
        status = context.middleware.call_sync("failover.status")
        if status == "BACKUP":
            return None

    job.set_progress(10, "Enumerating system disks")
    sed_enabled_system = context.middleware.call_sync("system.sed_enabled")
    sys_disks = context.call_sync2(context.s.device.get_disks, True)
    number_of_disks = log_disk_info(context, sys_disks)

    job.set_progress(20, "Enumerating disk information from database")
    db_disks = context.middleware.call_sync("datastore.query", "storage.disk", [], {"order_by": ["disk_expiretime"]})

    options = {"send_events": False, "ha_sync": False}
    seen_disks = {}
    added = set()
    changed = set()
    deleted = set()
    dif_formatted_disks = []
    increment = round((40 - 20) / max(number_of_disks, 1), 3)  # 20% of the total percentage
    progress_percent = 40.0
    for idx, disk in enumerate(db_disks, start=1):
        progress_percent += increment
        job.set_progress(progress_percent, f"Syncing disk {idx}/{number_of_disks}")

        original_disk = disk.copy()

        name = ident_to_dev(disk["disk_identifier"], sys_disks)
        if not name or dev_to_ident(name, sys_disks) != disk["disk_identifier"]:
            # 1. can't translate identitifer to device
            # 2. or can't translate device to identifier
            if not disk["disk_expiretime"]:
                disk["disk_expiretime"] = utc_now() + timedelta(days=DISK_EXPIRECACHE_DAYS)
                context.middleware.call_sync("datastore.update", "storage.disk", disk["disk_identifier"], disk, options)
                deleted.add(disk["disk_identifier"])
            elif disk["disk_expiretime"] < utc_now():
                # Disk expire time has surpassed, go ahead and remove it
                if disk["disk_kmip_uid"]:
                    context.call_sync2(
                        context.s.kmip.reset_sed_disk_password,
                        disk["disk_identifier"],
                        disk["disk_kmip_uid"],
                        background=True,
                    )
                context.middleware.call_sync("datastore.delete", "storage.disk", disk["disk_identifier"], options)
            continue
        else:
            disk["disk_expiretime"] = None
            disk["disk_name"] = name

        if name in sys_disks:
            if sys_disks[name].dif:
                dif_formatted_disks.append(name)

            map_device_disk_to_db(disk, sys_disks[name])
            if sed_enabled_system and disk["disk_sed"] is None:
                disk["disk_sed"] = context.call_sync2(context.s.disk.is_sed, name)

        if name not in sys_disks and not disk["disk_expiretime"]:
            # If for some reason disk is not identified as a system disk mark it to expire.
            disk["disk_expiretime"] = utc_now() + timedelta(days=DISK_EXPIRECACHE_DAYS)

        if disk_changed(disk, original_disk):
            context.middleware.call_sync("datastore.update", "storage.disk", disk["disk_identifier"], disk, options)
            changed.add(disk["disk_identifier"])

        seen_disks[name] = disk

    qs = None
    progress_percent = 70
    for name in filter(lambda x: x not in seen_disks, sys_disks):
        progress_percent += increment
        disk_identifier = dev_to_ident(name, sys_disks)
        if qs is None:
            qs = context.middleware.call_sync("datastore.query", "storage.disk")

        if existing := [i for i in qs if i["disk_identifier"] == disk_identifier]:
            new = False
            disk = existing[0]
            job.set_progress(progress_percent, f"Updating disk {name!r}")
        else:
            new = True
            disk = {"disk_identifier": disk_identifier}
            job.set_progress(progress_percent, f"Syncing new disk {name!r}")

        original_disk = disk.copy()
        disk["disk_name"] = name
        map_device_disk_to_db(disk, sys_disks[name])
        if sed_enabled_system and (new or disk.get("disk_sed") is None):
            disk["disk_sed"] = context.call_sync2(context.s.disk.is_sed, name)

        if sys_disks[name].dif:
            dif_formatted_disks.append(name)

        if not new:
            if disk_changed(disk, original_disk):
                context.middleware.call_sync("datastore.update", "storage.disk", disk["disk_identifier"], disk, options)
                changed.add(disk["disk_identifier"])
        else:
            context.middleware.call_sync("datastore.insert", "storage.disk", disk, options)
            added.add(disk["disk_identifier"])
            qs.append(disk)

    if dif_formatted_disks:
        context.call_sync2(context.s.alert.oneshot_create, DifFormattedAlert(", ".join(dif_formatted_disks)))
    else:
        context.call_sync2(context.s.alert.oneshot_delete, "DifFormatted", None)

    if added or changed or deleted:
        job.set_progress(92, "Restarting necessary services")
        context.call_sync2(context.s.disk.restart_services_after_sync)

        # we query the db again since we've made changes to it
        job.set_progress(94, "Emitting disk events")
        disks = {i.identifier: i for i in context.call_sync2(context.s.disk.query, [])}
        for add in added:
            context.middleware.send_event("disk.query", "ADDED", id=add, fields=disks[add].model_dump())
        for change in changed:
            context.middleware.send_event("disk.query", "CHANGED", id=change, fields=disks[change].model_dump())
        for delete in deleted:
            context.middleware.send_event("disk.query", "REMOVED", id=delete)

    if opts.zfs_guid:
        job.set_progress(95, "Synchronizing ZFS GUIDs")
        context.call_sync2(context.s.disk.sync_all_zfs_guid)

    if licensed and status == "MASTER":
        job.set_progress(96, "Synchronizing database to standby controller")
        # there could be, literally, > 1k database changes in this method on large systems
        # so we're not sync'ing these db changes synchronously. Instead we're sync'ing the
        # entire database to the remote node after we're done. The (potential) speed
        # improvement this provides is substantial
        context.middleware.call_sync("failover.datastore.force_send")

    job.set_progress(100, "Syncing all disks complete")
    return "OK"


def sync_size_if_changed(context: ServiceContext, name: str) -> None:
    try:
        with open(f"/sys/block/{name}/size") as f:
            current_size = int(f.read().strip()) * 512
    except (FileNotFoundError, ValueError, OSError):
        return

    try:
        disk = context.middleware.call_sync(
            "datastore.query", "storage.disk", [("disk_name", "=", name)], {"get": True}
        )
    except IndexError:
        return

    try:
        stored_size = int(disk.get("disk_size") or 0)
    except (ValueError, TypeError):
        stored_size = 0

    if stored_size != current_size:
        context.middleware.call_sync(
            "datastore.update", "storage.disk", disk["disk_identifier"], {"disk_size": current_size}
        )


async def init_datastore_events_processor(context: ServiceContext) -> set[str]:
    return {
        disk["identifier"]
        for disk in await context.middleware.call(
            "datastore.query",
            "storage.disk",
            [("expiretime", "!=", None)],
            {"prefix": "disk_"},
        )
    }


def process_datastore_event(
    expired_disks: set[str],
    type_: str,
    kwargs: dict[str, Any],
) -> tuple[str, dict[str, Any]] | None:
    if type_ == "CHANGED" and "fields" in kwargs:
        if kwargs["fields"]["expiretime"] is not None:
            if kwargs["fields"]["identifier"] not in expired_disks:
                expired_disks.add(kwargs["fields"]["identifier"])
                return "REMOVED", {"id": kwargs["id"]}

            return None
        else:
            if kwargs["fields"]["identifier"] in expired_disks:
                expired_disks.remove(kwargs["fields"]["identifier"])
                return "ADDED", {"id": kwargs["id"], "fields": kwargs["fields"]}

    return type_, kwargs
