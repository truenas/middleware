from __future__ import annotations

import concurrent.futures
import errno
import os
from typing import TYPE_CHECKING, Any

from fenced.fence import ExitCode as FencedExitCodes
from truenas_pylibzfs import ZFSException
from truenas_pylicensed.features import LicenseFeature

from middlewared.api.base import dump
from middlewared.api.current import ZFSResourceSetArgsData, ZpoolCreate, ZpoolEntry, ZpoolListOptions
from middlewared.plugins.disk.resize import DiskResizeDisk
from middlewared.plugins.pool_.utils import ZPOOL_CACHE_FILE
from middlewared.service_exception import CallError, ValidationErrors

from .create_impl import create_pool
from .create_rules import (
    SCHEMA,
    CreateContext,
    check_acl_combination,
    check_dedup_entitlement,
    check_disks_unique,
    check_force_entitlement,
    check_min_disks,
    check_pool_absent,
    check_sed_entitlement,
    check_spare_sizes,
    dedup_requested,
    resolve_create_request,
    topology_disks,
)
from .zpool_list import EVENT_PROPERTIES

if TYPE_CHECKING:
    from middlewared.job import Job
    from middlewared.service import ServiceContext

__all__ = ("create_impl", "finish", "format_disks", "prepare_disks", "register", "rollback")


def _start_fenced(context: ServiceContext) -> None:
    rc = context.middleware.call_sync("failover.fenced.start")
    if not rc:
        return
    if rc == FencedExitCodes.ALREADY_RUNNING.value[0]:
        try:
            context.middleware.call_sync("failover.fenced.signal", {"reload": True})
        except Exception:
            context.logger.error("Unhandled exception reloading fenced", exc_info=True)
        return

    err = "Unexpected error starting fenced"
    for i in filter(lambda x: x.value[0] == rc, FencedExitCodes):
        err = i.value[1]
    raise CallError(err)


def _format_disk(context: ServiceContext, disk: str, size: int | None) -> None:
    if context.call_sync2(context.s.disk.sed_unlock_impl, disk, True) is False:
        # returns None or boolean, None we can safely ignore
        raise CallError(f"Failed to unlock {disk!r}. Check /var/log/middlewared.log")
    context.call_sync2(context.s.disk.format, disk, size)


def format_disks(
    context: ServiceContext,
    job: Job,
    disks: dict[str, int | None],
    base_percentage: int = 0,
    upper_percentage: int = 100,
) -> dict[str, str]:
    """Unlock and format the disks, 16 at a time, and return the path of the ZFS partition on each.

    ``disks`` maps each disk to the size its partition must have, None for the whole disk.
    """
    total = len(disks)
    step = (upper_percentage - base_percentage) / total
    executor = concurrent.futures.ThreadPoolExecutor(max_workers=16)
    try:
        futures = [executor.submit(_format_disk, context, disk, size) for disk, size in disks.items()]
        for formatted, future in enumerate(concurrent.futures.as_completed(futures), start=1):
            future.result()
            job.set_progress(base_percentage + formatted * step, f"Formatting disks ({formatted}/{total})")
    finally:
        # A disk that fails stops the formatting; the disks still queued are left untouched.
        executor.shutdown(cancel_futures=True)

    context.call_sync2(context.s.disk.sync_all).wait_sync(raise_error=True)

    zfs_part_type = context.call_sync2(context.s.disk.get_zfs_part_type)
    paths: dict[str, str] = {}
    for disk in disks:
        devname = context.call_sync2(context.s.disk.gptid_from_part_type, disk, zfs_part_type)
        paths[disk] = f"/dev/{devname}"
    return paths


def prepare_disks(
    context: ServiceContext,
    job: Job,
    disks: list[str],
    log_disks: list[str],
    all_sed: bool,
    schema: str,
) -> dict[str, str]:
    """Take the disks a new pool will be built on, in the only safe order, and return their ZFS partitions.

    Shared by ``pool.create`` and ``zpool.create``.
    """
    if all_sed:
        context.call_sync2(context.s.disk.setup_sed_disks_for_pool, disks, f"{schema}.topology", True)

    # WARNING: Fenced MUST NOT start (or reload) until SED provisioning above
    # has completed. Its persistent reservation register/acquire burst racing
    # the TCG Security Send/Receive session corrupts controller state on some
    # SED drive firmware (observed on TCG Ruby 1.0 NVMe). SED setup writes no
    # user data, so fencing is only required before disks are written to
    # (resize, format, zpool create), all of which happen below.
    if context.middleware.call_sync("failover.licensed"):
        _start_fenced(context)

    if log_disks and (osize := context.call_sync2(context.s.system.advanced.config).overprovision):
        # will log errors if there are any so it won't crash here (this matches CORE behavior)
        resize = [DiskResizeDisk(name=disk, size=osize) for disk in log_disks]
        context.call_sync2(context.s.disk.resize, resize, True).wait_sync()

    os.makedirs(os.path.dirname(ZPOOL_CACHE_FILE), exist_ok=True)
    return format_disks(context, job, dict.fromkeys(disks), 0, 30)


def register(context: ServiceContext, name: str, all_sed: bool) -> int:
    """Make a freshly created pool a TrueNAS pool and return its database id.

    Inherits the mountpoint again (creation sets it, which makes the source
    "local"), mounts the root, and adds the ``storage.volume`` and default
    ``storage.scrub`` rows. Shared by ``pool.create`` and ``zpool.create``.
    """
    guid = context.call_sync2(context.s.zpool.list_impl, ZpoolListOptions(pool_names=[name]))[0]["guid"]
    context.call_sync2(
        context.s.zfs.resource.set_impl,
        ZFSResourceSetArgsData(path=name, inherit=["mountpoint"], bypass=True),
    )
    context.call_sync2(context.s.zfs.resource.mount, name)
    pool_id: int = context.middleware.call_sync(
        "datastore.insert",
        "storage.volume",
        {"name": name, "guid": guid, "all_sed": all_sed},
        {"prefix": "vol_"},
    )
    context.middleware.call_sync("datastore.insert", "storage.scrub", {"volume": pool_id}, {"prefix": "scrub_"})
    return pool_id


def rollback(context: ServiceContext, name: str) -> None:
    """Destroy a pool that was created but could not be registered, and drop its row if it got one."""
    try:
        # The root dataset may be mounted and busy by now; force unmounts it anyway.
        context.call_sync2(context.s.zpool.destroy_impl, name, True)
    except Exception:
        context.logger.warning("%s: failed to destroy the pool while rolling back its creation", name, exc_info=True)
    # The name was free before the creation, so a row that has it now is ours.
    context.middleware.call_sync("datastore.delete", "storage.volume", [["name", "=", name]], {"prefix": "vol_"})


def finish(context: ServiceContext, name: str, pool_id: int) -> dict[str, Any]:
    """Run the post-creation hooks and events and return the ``pool.query`` entry."""
    # There is really no point in waiting for all these services to reload so do
    # them in the background.
    context.middleware.call_sync("pool.restart_services", background=True)

    pool: dict[str, Any] = context.middleware.call_sync("pool.get_instance", pool_id)
    context.middleware.call_hook_sync("pool.post_create", pool=pool)
    context.middleware.call_hook_sync("pool.post_create_or_update", pool=pool)
    context.middleware.send_event("pool.query", "ADDED", id=pool_id, fields=pool)
    context.call_sync2(context.s.zpool.send_change_event, name, "ADDED")
    return pool


def create_impl(context: ServiceContext, tls: Any, job: Job, data: ZpoolCreate) -> ZpoolEntry:
    name = data.name
    properties, filesystem_properties = resolve_create_request(data)
    ctx = CreateContext(properties=properties, filesystem_properties=filesystem_properties)

    check_disks_unique(data)
    check_min_disks(data)
    check_acl_combination(data, ctx)

    # The entitlements are settled before any disk is looked at so an
    # unlicensed request fails without further work.
    if dedup_requested(data):
        ctx.dedup_entitlement = context.call_sync2(context.s.truenas.entitlements.check, LicenseFeature.DEDUP)
        check_dedup_entitlement(data, ctx)
    if data.all_sed:
        ctx.sed_entitlement = context.call_sync2(context.s.truenas.entitlements.check, LicenseFeature.SED)
        check_sed_entitlement(data, ctx)
    if data.force_topology:
        ctx.support_entitlement = context.call_sync2(context.s.truenas.entitlements.check, LicenseFeature.SUPPORT)
        check_force_entitlement(data, ctx)

    # ZFS judges the rest before any disk is formatted. This also runs before
    # the name is looked up, since the lookup needs a valid one.
    disks = [disk for disk, _ in topology_disks(data)]
    create_pool(tls.lzh, data, ctx, dict(zip(disks, disks)), dry_run=True)

    # an imported pool of that name, registered or not, or a registered but
    # exported one both take the name
    ctx.pool_exists = bool(
        context.call_sync2(context.s.zpool.list_impl, ZpoolListOptions(pool_names=[name]))
        or context.middleware.call_sync("datastore.query", "storage.volume", [["name", "=", name]], {"prefix": "vol_"})
    )
    check_pool_absent(data, ctx)

    verrors = ValidationErrors()
    verrors.add_child(
        SCHEMA, context.call_sync2(context.s.disk.check_disks_availability, disks, data.allow_duplicate_serials)
    )
    verrors.check()
    ctx.disk_sizes = {i.name: i.size_bytes for i in context.call_sync2(context.s.disk.get_disks, disks)}
    check_spare_sizes(data, ctx)

    log_disks: list[str] = []
    for vdev in data.topology.log:
        log_disks.extend(vdev.disks)
    devices = prepare_disks(context, job, disks, log_disks, data.all_sed, SCHEMA)

    job.set_progress(90, "Creating ZFS Pool")
    try:
        create_pool(tls.lzh, data, ctx, devices)
    except ZFSException as e:
        raise CallError(f"{name!r}: failed to create pool: {e}") from e

    job.set_progress(95, "Setting pool options")
    try:
        pool_id = register(context, name, data.all_sed)
    except Exception:
        rollback(context, name)
        raise

    finish(context, name, pool_id)
    options = ZpoolListOptions(
        pool_names=[name],
        topology=True,
        scan=True,
        properties=[*EVENT_PROPERTIES, *dump(properties, exclude_none=True)],
    )
    entries = context.call_sync2(context.s.zpool.list, options)
    if not entries:
        raise CallError(f"{name!r} was created but is no longer registered", errno.ENOENT)
    return entries[0]
