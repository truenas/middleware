from __future__ import annotations

from collections.abc import Callable, Collection
import logging
from types import MappingProxyType
from typing import Any
import uuid

import truenas_pylibzfs
from truenas_pylibzfs import lzc

__all__ = ("SystemDatasetCopy", "remove_copy_snapshots")

SNAPSHOT_PREFIX = "sysdataset-migrate-"
# The system dataset is never encrypted, also when the root of the new pool is. The datasets beneath it inherit both
# properties. Without the mountpoint, something could mount an unfinished copy beneath the root of the pool.
ROOT_PROPERTIES = MappingProxyType({"encryption": "off", "mountpoint": "legacy"})

logger = logging.getLogger("system_dataset")


def add_dataset(dataset: Any, names: list[str]) -> bool:
    names.append(dataset.name)
    dataset.iter_filesystems(callback=add_dataset, state=names)
    return True


def add_copy_snapshot(snapshot: Any, names: list[str]) -> bool:
    if snapshot.name.partition("@")[2].startswith(SNAPSHOT_PREFIX):
        names.append(snapshot.name)
    return True


def report_progress(sent: int, _: int, state: tuple[Callable[[float], None], int, int]) -> None:
    """`state` has the function that gets the share, the bytes of the streams before this one and of all streams."""
    progress, before, total = state
    progress(min((before + sent) / total, 1.0))


def dataset_names(lz: Any, root: str) -> list[str]:
    """The dataset `root` and all filesystems beneath it. A parent comes before its children."""
    names: list[str] = []
    add_dataset(lz.open_resource(name=root), names)
    return names


def exists(lz: Any, name: str) -> bool:
    try:
        lz.open_resource(name=name)
    except truenas_pylibzfs.ZFSException as e:
        if e.code == truenas_pylibzfs.ZFSError.EZFS_NOENT:
            return False
        raise
    return True


class SystemDatasetCopy:
    """
    A copy of `<source_pool>/.system` on another pool.

    The first `update` copies everything, and each later one copies the changes since the one before it. So the first
    one can run while services write to the source, and only the last one needs a source that does not change.

    Each dataset has its own stream, which holds no properties. ZFS refuses a recursive stream when one of the
    datasets is encrypted. `setup_datasets` sets the properties of the copy.
    """

    def __init__(
        self,
        source_pool: str,
        target_pool: str,
        *,
        skip: Collection[str],
        destroy: Callable[[str], None],
    ) -> None:
        """
        `skip` has the names beneath `.system` that are not copied. `destroy` destroys a dataset and everything
        beneath it.
        """
        self.source_pool = source_pool
        self.source = f"{source_pool}/.system"
        self.target = f"{target_pool}/.system"
        self.skip = frozenset(f"/{name}" for name in skip)
        self.destroy = destroy
        self.tag = f"{SNAPSHOT_PREFIX}{uuid.uuid4().hex[:12]}"
        self.updates = 0

    def update(self, progress: Callable[[float], None] | None = None) -> None:
        """
        Copy the changes since the last call. The copy then is the same as the source at one moment during this call.
        `progress` gets the share that is done, from 0 to 1.
        """
        previous = f"{self.tag}-{self.updates}"
        self.updates += 1
        snapshot = f"{self.tag}-{self.updates}"
        self.take_snapshots(snapshot)

        lz = truenas_pylibzfs.open_handle()
        streams = []
        for dataset in dataset_names(lz, self.source):
            name = dataset.removeprefix(self.source)
            # A dataset that was made after the snapshot is not in it
            if name in self.skip or not exists(lz, f"{dataset}@{snapshot}"):
                continue
            # Without the previous snapshot on both sides, ZFS cannot send only the changes. This is a dataset of the
            # first update, or one that was made again since then.
            changes = all(exists(lz, f"{root}{name}@{previous}") for root in (self.source, self.target))
            base = f"{dataset}@{previous}" if changes else None
            streams.append((name, base, lzc.send_space(snapname=f"{dataset}@{snapshot}", fromsnap=base)))

        total = sum(size for _, _, size in streams) or 1
        done = 0
        for name, base, size in streams:
            target = f"{self.target}{name}"
            if base is None and exists(lz, target):
                self.destroy(target)

            lzc.local_replicate(
                source=f"{self.source}{name}@{snapshot}",
                dest=f"{target}@{snapshot}",
                fromsnap=base,
                props=dict(ROOT_PROPERTIES) if base is None and not name else None,
                # ZFS otherwise refuses the changes when something wrote to the copy
                force=True,
                progress_callback=None if progress is None else report_progress,
                progress_state=(progress, done, total),
            )
            done += size

    def take_snapshots(self, snapshot: str) -> None:
        """Snapshot the source and all datasets beneath it at the same moment."""
        result = lzc.run_channel_program(
            pool_name=self.source_pool,
            script=lzc.ChannelProgramEnum.TAKE_SNAPSHOTS,
            script_arguments=[self.source, snapshot],
            readonly=False,
        )
        if failed := result.get("return"):
            raise RuntimeError(f"{self.source}@{snapshot}: failed to take the snapshots: {failed!r}")


def remove_copy_snapshots(pool: str) -> None:
    """
    Remove the snapshots that a `SystemDatasetCopy` left on `<pool>/.system`, also those of one that a crash stopped.
    They would keep all data that the services delete. An error is logged.
    """
    names: list[str] = []
    try:
        lz = truenas_pylibzfs.open_handle()
        for dataset in dataset_names(lz, f"{pool}/.system"):
            lz.open_resource(name=dataset).iter_snapshots(callback=add_copy_snapshot, state=names, fast=True)
        if names:
            lzc.destroy_snapshots(snapshot_names=names)
    except Exception:
        logger.warning("%s/.system: failed to remove the snapshots of a copy", pool, exc_info=True)
