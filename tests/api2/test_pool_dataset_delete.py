import contextlib
import errno

import pytest

from middlewared.service_exception import CallError, ValidationError
from middlewared.test.integration.assets.nfs import nfs_share
from middlewared.test.integration.assets.pool import dataset
from middlewared.test.integration.assets.vm import vm
from middlewared.test.integration.utils import call, ssh, wait_for_event


@contextlib.contextmanager
def pinned_mountpoint(mountpoint):
    """Make `mountpoint` impossible to unmount from outside middleware."""
    pin = f"{mountpoint}/pin"
    ssh(f"mkdir {pin}")
    ssh(f"mount -t tmpfs tmpfs {pin}")
    try:
        yield pin
    finally:
        ssh(f"umount {pin}")
        ssh(f"rmdir {pin}")


@contextlib.contextmanager
def clone_of(ds):
    clone = f"{ds}_clone"
    call("pool.snapshot.create", {"dataset": ds, "name": "snap"})
    call("pool.snapshot.clone", {"snapshot": f"{ds}@snap", "dataset_dst": clone})
    try:
        yield clone
    finally:
        call("pool.dataset.delete", clone)


def test_pool_dataset_external_delete_sends_event():
    with dataset("test") as ds:
        with wait_for_event("pool.dataset.query", 10) as event:
            ssh(f"zfs destroy {ds}")

        assert event["result"] == {
            "msg": "removed",
            "collection": "pool.dataset.query",
            "id": ds,
        }


def test_pool_dataset_delete_reports_failed_destroy():
    with dataset("delete_busy") as ds:
        with pinned_mountpoint(f"/mnt/{ds}"):
            with pytest.raises(CallError) as e:
                call("pool.dataset.delete", ds)

        assert f"Failed to destroy {ds!r}" in e.value.errmsg
        assert call("pool.dataset.query", [["id", "=", ds]])


def test_pool_dataset_delete_refuses_dependent_clone():
    with dataset("delete_source") as ds, nfs_share(ds), clone_of(ds) as clone:
        with pytest.raises(ValidationError) as ve:
            call("pool.dataset.delete", ds, {"recursive": True})

        assert f"{ds!r} has dependent clones: {clone}." in ve.value.errmsg
        assert ve.value.errno == errno.ENOTEMPTY
        assert call("pool.dataset.query", [["id", "=", clone]])
        # Refused before the attachments are deleted
        assert call("sharing.nfs.query", [["path", "=", f"/mnt/{ds}"]])


def test_vm_delete_refuses_dependent_clone():
    with (
        dataset("delete_disk", {"type": "VOLUME", "volsize": 1024 * 1024}) as disk,
        clone_of(disk) as clone,
        vm({"name": "delete_source"}) as instance,
    ):
        attributes = {"dtype": "DISK", "path": f"/dev/zvol/{disk}"}
        call("vm.device.create", {"vm": instance["id"], "attributes": attributes})
        with pytest.raises(ValidationError) as ve:
            call("vm.delete", instance["id"], {"zvols": True})

        assert f"{disk!r} has dependent clones: {clone}." in ve.value.errmsg
        assert call("vm.query", [["id", "=", instance["id"]]])
        assert call("pool.dataset.query", [["id", "=", disk]])
        assert call("pool.dataset.query", [["id", "=", clone]])
