"""System dataset mount primitives.

Mount mechanics use the new mount API (`fsopen` / `fsconfig` / `fsmount`):

- `create_mount_one` builds a detached ZFS mount object held by an fd
  (no fork/exec, no PATH lookup -- just syscalls).
- `mount_hierarchy` mounts the parent .system dataset at a target_fd and
  nests each child mount inside the parent. Children become nested mounts
  of the parent, so they follow it when the parent is move_mount'd.
"""

import os

import truenas_os

from .utils import SYSDATASET_PATH, dataset_mountpoint

__all__ = ["create_mount_one", "mount_hierarchy"]


def create_mount_one(dataset_spec: dict) -> int:
    """Build a detached ZFS mount via the new mount API; return the mount fd."""
    fsfd = truenas_os.fsopen(fs_name="zfs", flags=truenas_os.FSOPEN_CLOEXEC)
    try:
        truenas_os.fsconfig(
            fs_fd=fsfd,
            cmd=truenas_os.FSCONFIG_SET_STRING,
            key="source",
            value=dataset_spec["name"],
        )
        truenas_os.fsconfig(fs_fd=fsfd, cmd=truenas_os.FSCONFIG_CMD_CREATE)
        return truenas_os.fsmount(fs_fd=fsfd, flags=truenas_os.FSMOUNT_CLOEXEC)
    finally:
        os.close(fsfd)


def mount_hierarchy(*, target_fd: int, datasets: list[dict]) -> None:
    """Mount the system dataset hierarchy under `target_fd`.

    The first spec entry is the parent (e.g. <pool>/.system); its mount
    lands at target_fd. Subsequent entries are nested mounts inside the
    parent's mount root, so the whole tree moves as a unit when the parent
    is later move_mount'd.
    """
    child_target_fd = None
    mntfd = None
    try:
        for idx, ds in enumerate(datasets):
            mntfd = create_mount_one(ds)
            if idx == 0:
                truenas_os.move_mount(
                    from_dirfd=mntfd,
                    from_path="",
                    to_dirfd=target_fd,
                    to_path="",
                    flags=(truenas_os.MOVE_MOUNT_F_EMPTY_PATH | truenas_os.MOVE_MOUNT_T_EMPTY_PATH),
                )
                # target_fd was opened before the mount landed, so it
                # references the underlying dir entry. Re-open by path so
                # subsequent lookups traverse INTO the new mount.
                child_target_fd = os.open(
                    os.readlink(f"/proc/self/fd/{target_fd}"),
                    os.O_DIRECTORY,
                )
            else:
                # child_target_fd already points at SYSDATASET_PATH, so the
                # mount lands at the dataset's absolute mountpoint reduced to a
                # path relative to that root. Must be a single component: the
                # os.mkdir below has no makedirs semantics, so a nested
                # mountpoint override would fail here.
                target_path = os.path.relpath(dataset_mountpoint(ds), SYSDATASET_PATH)
                chown = dict(ds["chown_config"])
                mode = chown.pop("mode")
                try:
                    os.mkdir(target_path, dir_fd=child_target_fd, mode=mode)
                except FileExistsError:
                    os.chmod(target_path, dir_fd=child_target_fd, mode=mode)
                os.chown(target_path, dir_fd=child_target_fd, **chown)
                truenas_os.move_mount(
                    from_dirfd=mntfd,
                    from_path="",
                    to_dirfd=child_target_fd,
                    to_path=target_path,
                    flags=truenas_os.MOVE_MOUNT_F_EMPTY_PATH,
                )
            os.close(mntfd)
            mntfd = None
    finally:
        if child_target_fd is not None:
            os.close(child_target_fd)
        if mntfd is not None:
            os.close(mntfd)
