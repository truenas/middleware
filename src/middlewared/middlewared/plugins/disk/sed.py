from __future__ import annotations

import asyncio
import errno
from typing import TYPE_CHECKING, Any, Literal

from middlewared.api.base import BaseModel
from middlewared.api.current import (
    DiskEntry,
    DiskResetSedArgs,
    DiskSetupSedArgs,
    DiskUnlockSedArgs,
    QueryOptions,
)
from middlewared.service_exception import CallError, ValidationErrors
from middlewared.utils.asyncio_ import asyncio_map
from middlewared.utils.disks_ import disk_class

if TYPE_CHECKING:
    from middlewared.service import ServiceContext


class DiskSedCredential(BaseModel):
    name: str
    passwd: str


class DiskSedSetupDisk(BaseModel):
    name: str
    real_name: str
    passwd: str
    global_passwd: str
    sed_status: str


class DiskSetupSedDiskArgs(BaseModel):
    disk: DiskSedSetupDisk


class DiskSetupSedDiskResult(BaseModel):
    result: tuple[bool, str, str | None]


class DiskMapDisksToPasswdArgs(BaseModel):
    disk_name: str | None = None


class DiskMapDisksToPasswdResult(BaseModel):
    result: list[DiskSedCredential]


SED_QUERY_OPTIONS = QueryOptions(
    extra={"sed_status": True, "passwords": True, "real_names": True},
    force_sql_filters=True,
)


async def setup_sed_disk(disk: DiskSedSetupDisk) -> tuple[bool, str, str | None]:
    """Unlock or initialize a SED disk for a pool and return `(success, disk_name, error)`."""
    password = disk.passwd or disk.global_passwd
    device = disk_class.DiskEntry(name=disk.real_name, devpath=f"/dev/{disk.real_name}")
    if disk.sed_status == "UNINITIALIZED":
        result, error = await asyncio.to_thread(device.sed_initial_setup, password)
        if result == "SUCCESS":
            return True, disk.name, None
        return False, disk.name, error or f"initial setup returned {result!r}"
    elif disk.sed_status == "LOCKED":
        success, error = await asyncio.to_thread(device.sed_unlock, password)
        if success:
            return True, disk.name, None
        return False, disk.name, f"unlock failed: {error}"

    return False, disk.name, f"unexpected sed_status {disk.sed_status!r}"


async def setup_sed_disks_for_pool(
    context: ServiceContext,
    disks: list[str],
    schema_name: str,
    validate_all_disks_are_sed: bool,
) -> None:
    # This will be called during pool create/update when topology is being manipulated
    # we will be doing some extra steps for SED based disks here
    # What we would like to do at this point would be to see if we have SED based disks and if yes,
    # do the following:
    # 1) We have some disks which are locked but there is no global SED pass - raise validation error
    # 2) If any of them is locked, try to unlock with global sed password
    # 3) If any of them are uninitialized, try to initialize them using global sed pass
    # 4) If anything fails in 2/3, let's raise an appropriate error
    verrors = ValidationErrors()
    filters: list[Any] = [["name", "in", list(disks)]]
    if validate_all_disks_are_sed is False:
        filters.append(["sed", "=", True])

    disks_to_check = await context.call2(context.s.disk.query, filters, SED_QUERY_OPTIONS)
    to_setup_sed_disks = []
    failed_sed_status_disks = []
    non_sed_disks = []
    for disk in disks_to_check:
        status = disk.sed_status
        if status in ("UNINITIALIZED", "LOCKED"):
            to_setup_sed_disks.append(disk)
        elif status == "FAILED":
            failed_sed_status_disks.append(disk.name)
        elif status == "NO_SED" or (validate_all_disks_are_sed and not disk.sed):
            non_sed_disks.append(disk.name)

    if non_sed_disks:
        verrors.add(
            schema_name,
            f"Following disk(s) are not SED: {', '.join(non_sed_disks)!r}",
        )

    if failed_sed_status_disks:
        # Ideally shouldn't happen but if it does, let's add a validation error and raise, no point in going
        # further
        verrors.add(schema_name, f"Failed to query status of {', '.join(failed_sed_status_disks)!r} SED disk(s).")

    verrors.check()

    if not to_setup_sed_disks:
        return

    global_sed_password = (await context.call2(context.s.system.advanced.sed_global_password)).get_secret_value()
    if not global_sed_password:
        verrors.add(
            schema_name,
            "Global SED password must be set when uninitialized or locked SED disks are being used in a pool",
        )
        verrors.check()

    for disk in to_setup_sed_disks:
        if disk.sed_status != "UNINITIALIZED":
            continue
        device = disk_class.DiskEntry(name=str(disk.real_name), devpath=f"/dev/{disk.real_name}")
        password = disk.passwd.get_secret_value() or global_sed_password
        is_global = not disk.passwd.get_secret_value()
        if error := await asyncio.to_thread(device.sed_password_error, password, is_global):
            verrors.add(schema_name, error)
    verrors.check()

    failed_setup_disks = []
    for success, disk_name, error in await asyncio_map(
        lambda disk: context.call2(
            context.s.disk.setup_sed_disk,
            DiskSedSetupDisk(
                name=disk.name,
                real_name=str(disk.real_name),
                passwd=disk.passwd.get_secret_value(),
                global_passwd=global_sed_password,
                sed_status=str(disk.sed_status),
            ),
        ),
        to_setup_sed_disks,
        limit=16,
    ):
        if success is False:
            failed_setup_disks.append(f"{disk_name} ({error})")

    if failed_setup_disks:
        verrors.add(schema_name, f"Failed to setup SED disk(s): {', '.join(failed_setup_disks)}")
        verrors.check()


async def common_sed_validation(
    context: ServiceContext,
    schema: str,
    name: str,
    status_to_check: str | None = None,
) -> tuple[DiskEntry, ValidationErrors]:
    verrors = ValidationErrors()
    if not await context.middleware.call("system.sed_enabled"):
        verrors.add(f"{schema}.name", "System is not licensed for SED functionality.")
    verrors.check()

    disks = await context.call2(context.s.disk.query, [["name", "=", name]], SED_QUERY_OPTIONS)
    if not disks:
        verrors.add(f"{schema}.name", f"{name!r} is not a valid disk")

    verrors.check()

    disk = disks[0]
    if not disk.sed:
        verrors.add(f"{schema}.name", f"{name!r} is not a SED disk")

    verrors.check()

    if status_to_check is not None and disk.sed_status != status_to_check:
        verrors.add(f"{schema}.name", f"{name!r} SED status is not {status_to_check} (currently is {disk.sed_status})")

    verrors.check()
    return disk, verrors


async def reset_sed(context: ServiceContext, options: DiskResetSedArgs) -> Literal[True]:
    disk, verrors = await common_sed_validation(context, "disk_reset_sed", options.name)
    device = disk_class.DiskEntry(name=str(disk.real_name), devpath=f"/dev/{disk.real_name}")
    success, message = await asyncio.to_thread(device.sed_factory_reset, options.psid)
    if not success:
        raise CallError(f"Failed to reset SED disk {disk.name!r} ({message})")

    # Let's please remove the password set on the disk as well at this point
    await context.middleware.call("datastore.update", "storage_disk", disk.identifier, {"disk_passwd": ""})
    await context.call2(context.s.kmip.sync_sed_keys, [disk.identifier])

    return True


async def setup_sed(context: ServiceContext, options: DiskSetupSedArgs) -> Literal[True]:
    disk, verrors = await common_sed_validation(context, "disk_sed_setup", options.name, "UNINITIALIZED")
    given_password = options.password.get_secret_value()
    password = (
        given_password
        or disk.passwd.get_secret_value()
        or (await context.call2(context.s.system.advanced.sed_global_password)).get_secret_value()
    )
    if not password:
        verrors.add("disk_sed_setup.password", "Please specify a password to be used for setting up SED disk")

    verrors.check()

    device = disk_class.DiskEntry(name=str(disk.real_name), devpath=f"/dev/{disk.real_name}")
    is_global = not (given_password or disk.passwd.get_secret_value())
    if error := await asyncio.to_thread(device.sed_password_error, password, is_global):
        verrors.add("disk_sed_setup.password", error)
    verrors.check()

    status, error = await asyncio.to_thread(device.sed_initial_setup, password)
    if status != "SUCCESS":
        reason = error or f"got {status!r} status"
        raise CallError(f"Failed to set up SED disk {disk.name!r} ({reason})")

    # If a user had provided password, we would like to save that to the disk now
    if given_password:
        await context.middleware.call(
            "datastore.update",
            "storage_disk",
            disk.identifier,
            {
                "disk_passwd": given_password,
            },
        )
        await context.call2(context.s.kmip.sync_sed_keys, [disk.identifier])

    return True


async def unlock_sed(context: ServiceContext, options: DiskUnlockSedArgs) -> Literal[True]:
    disk, verrors = await common_sed_validation(context, "disk_sed_unlock", options.name, "LOCKED")
    given_password = options.password.get_secret_value()
    disk_password = disk.passwd.get_secret_value()
    global_sed_password = (await context.call2(context.s.system.advanced.sed_global_password)).get_secret_value()
    password = given_password or disk_password or global_sed_password
    if not password:
        verrors.add("disk_sed_unlock.password", "Please specify a password to be used for unlocking SED disk")
    verrors.check()

    device = disk_class.DiskEntry(name=str(disk.real_name), devpath=f"/dev/{disk.real_name}")
    success, error = await asyncio.to_thread(device.sed_unlock, password)
    if not success:
        raise CallError(f"Failed to unlock SED disk {disk.name!r} ({error!r})", errno.EACCES)

    # After discussion with William, the idea behind this method is to cater for those cases
    # where user inserted a new disk perhaps and it is locked and it's password differs from
    # the global password.
    # In such a case, we would like to update the password in the database to reflect that case
    # but that would only be done if the password differs from the disk entry and the global sed password
    # entry.
    if given_password:
        # If this is set, it means that this was used to unlock the disk and it worked
        # Let's just see now that if it is same as disk pass or the global pass
        update_pass = False
        if disk_password:
            if given_password != disk_password:
                update_pass = True
        elif global_sed_password and given_password != global_sed_password:
            update_pass = True

        if update_pass:
            await context.middleware.call(
                "datastore.update",
                "storage_disk",
                disk.identifier,
                {"disk_passwd": given_password},
            )
            await context.call2(context.s.kmip.sync_sed_keys, [disk.identifier])

    return True


async def should_try_unlock(context: ServiceContext, force: bool) -> bool:
    if force:
        # vrrp_master event will set this to True
        return True

    # on an HA system, if both controllers manage to send
    # SED commands at the same time, then it can cause issues
    # where, ultimately, the disks don't get unlocked
    return await context.middleware.call("failover.status") in ("MASTER", "SINGLE")


async def map_disks_to_passwd(context: ServiceContext, disk_name: str | None) -> list[DiskSedCredential]:
    global_passwd = (await context.call2(context.s.system.advanced.sed_global_password)).get_secret_value()
    disks = []
    filters = []
    if disk_name is not None:
        filters.append(["real_name", "=", disk_name])
    for disk in await context.call2(
        context.s.disk.query,
        filters,
        QueryOptions(extra={"passwords": True, "real_names": True}),
    ):
        name = disk.real_name
        if name is None:
            # The disk's identifier doesn't currently resolve to a present
            # device (e.g. pulled, or not yet enumerated after failover).
            # We can't unlock a device node we can't locate, so skip it.
            context.logger.warning("%s: SED disk has no resolvable device, skipping unlock", disk.identifier)
            continue
        # user can specify a per-disk password and/or a global password
        # we default to using the per-disk password with fallback to global
        passwd = disk.passwd.get_secret_value() or global_passwd
        if passwd:
            disks.append(DiskSedCredential(name=name, passwd=passwd))
    return disks


async def sed_unlock_all(context: ServiceContext, force: bool) -> bool | None:
    if not await should_try_unlock(context, force):
        return None

    disks_to_unlock = await map_disks_to_passwd(context, None)
    if not disks_to_unlock:
        return None

    async def _unlock(d: DiskSedCredential) -> tuple[str, bool, str | None]:
        device = disk_class.DiskEntry(name=d.name, devpath=f"/dev/{d.name}")
        success, error = await asyncio.to_thread(device.sed_unlock, d.passwd)
        return d.name, success, error

    failed_to_unlock = []
    for name, success, error in await asyncio_map(_unlock, disks_to_unlock, limit=16):
        if not success:
            context.logger.warning("/dev/%s: failed to unlock SED disk: %s", name, error)
            failed_to_unlock.append(name)

    if failed_to_unlock:
        raise CallError("Failed to unlock SED disk(s), check /var/log/middlewared.log for details", errno.EACCES)

    return True


async def sed_unlock_impl(context: ServiceContext, disk_name: str, force: bool) -> bool | None:
    if not await should_try_unlock(context, force):
        return None

    disks = await map_disks_to_passwd(context, disk_name)
    if not disks:
        return None

    device = disk_class.DiskEntry(name=disks[0].name, devpath=f"/dev/{disks[0].name}")
    success, error = await asyncio.to_thread(device.sed_unlock, disks[0].passwd)
    return success


def is_sed(disk_name: str) -> bool | None:
    return disk_class.DiskEntry(name=disk_name, devpath=f"/dev/{disk_name}").is_sed()


async def sed_initial_setup(context: ServiceContext, disk_name: str, password: str) -> str | None:
    # on an HA system, if both controllers manage to send
    # SED commands at the same time, then it can cause issues
    # where, ultimately, the disks don't get unlocked
    if await context.middleware.call("failover.licensed"):
        if await context.middleware.call("failover.status") == "BACKUP":
            return None

    device = disk_class.DiskEntry(name=disk_name, devpath=f"/dev/{disk_name}")
    return (await asyncio.to_thread(device.sed_initial_setup, password))[0]
