from __future__ import annotations

import asyncio
import os
import subprocess
from typing import TYPE_CHECKING

from middlewared.api.base import BaseModel
from middlewared.service_exception import CallError, ValidationErrors
from middlewared.utils import UnexpectedFailure, run

if TYPE_CHECKING:
    from middlewared.job import Job
    from middlewared.service import ServiceContext


class DiskResizeDisk(BaseModel):
    name: str
    size: int | None = None
    """Size in gigabytes to overprovision the disk to. `null` restores the original size of the disk."""


class DiskResizeArgs(BaseModel):
    data: list[DiskResizeDisk]
    sync: bool = True
    """Synchronize the new size of the disks with the database cache."""
    raise_error: bool = False
    """Raise a `CallError` when a disk fails to resize instead of logging the failure."""


class DiskResizeResult(BaseModel):
    result: None


async def resize_impl(disk: DiskResizeDisk) -> None:
    cmd = ["disk_resize", disk.name]
    err = f"DISK: {disk.name!r}"
    if disk.size:
        err += f" SIZE: {disk.size} gigabytes"
        cmd.append(f"{disk.size}G")

    try:
        cp = await run(cmd, stderr=subprocess.STDOUT, encoding="utf-8")
    except Exception as e:
        err += f" ERROR: {str(e)}"
        raise UnexpectedFailure(err)

    if cp.returncode != 0:
        err += f" ERROR: {cp.stdout}"
        raise OSError(cp.returncode, os.strerror(cp.returncode), err)


async def resize(
    context: ServiceContext,
    job: Job,
    data: list[DiskResizeDisk],
    sync: bool,
    raise_error: bool,
) -> None:
    verrors = ValidationErrors()
    names: list[str] = []
    for disk in data:
        if disk.name in names:
            verrors.add("disk.resize", f"Disk {disk.name!r} specified more than once.")
        else:
            names.append(disk.name)

    if not names:
        verrors.add("disk.resize", "At least 1 disk must be provided")

    verrors.check()

    exceptions = await asyncio.gather(*[resize_impl(disk) for disk in data], return_exceptions=True)
    failures = []
    success = []
    for disk, exc in zip(data, exceptions):
        if isinstance(exc, Exception):
            failures.append(str(exc))
        else:
            context.logger.info("Successfully resized %r", disk.name)
            success.append(disk.name)

    if sync and success:
        if len(success) > 1:
            await (await context.call2(context.s.disk.sync_all)).wait()
        else:
            await context.call2(context.s.disk.sync, success[0])

    if failures:
        err = f"Failure resizing: {', '.join(failures)}"
        if raise_error:
            raise CallError(err)
        context.logger.error(err)
