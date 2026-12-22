from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import errno
import logging
import os
from typing import TYPE_CHECKING

from truenas_pydisk.block import open_disk, reread_partitions

from middlewared.utils.disks_.disk_class import iterate_disks

if TYPE_CHECKING:
    from middlewared.job import Job
    from middlewared.service import ServiceContext

logger = logging.getLogger(__name__)


def taste_it(disk: str) -> None:
    try:
        # Do not wait for the lock of a disk that another process changes, for example a wipe.
        with open_disk(disk, os.O_WRONLY, lock=False) as fd:
            reread_partitions(fd)
    except OSError as e:
        # EBUSY means the disk is in use, so the kernel will not
        # reread its partition table. That is expected, not a failure.
        if e.errno != errno.EBUSY:
            logger.error("%s: failed to retaste disk: %s", disk, e)


def retaste_disks_impl(disk_serials: list[str] | None = None) -> None:
    if disk_serials is None:
        disks = {i.devpath for i in iterate_disks()}
    else:
        disks = {i.devpath for i in iterate_disks() if i.serial in disk_serials}

    # Retasting is two blocking system calls per disk and both release
    # the GIL, so threads run them in parallel. We have systems with 1k+
    # disks and this runs, potentially, on failover event, hence more
    # threads than the default (they only wait on the kernel).
    with ThreadPoolExecutor(max_workers=64) as executor:
        list(executor.map(taste_it, disks))


def retaste(context: ServiceContext, job: Job, disks_serials: list[str] | None) -> str:
    job.set_progress(85, "Retasting disks")
    retaste_disks_impl(disks_serials)

    job.set_progress(95, "Waiting for disk events to settle")
    context.call_sync2(context.s.device.settle_udev_events)

    job.set_progress(100, "Retasting disks done")
    return "SUCCESS"
