import contextlib

import pytest

from assets.unlock_restart import marker_mock, model_mock
from middlewared.test.integration.assets.container import (
    ALPINE_IMAGE_NAME,
    configure_bridge,
    container,
    resolve_image,
)
from middlewared.test.integration.assets.pool import another_pool, dataset
from middlewared.test.integration.utils import call, mock, ssh


@pytest.fixture(scope="module")
def nfs_service():
    enable = call("service.query", [["service", "=", "nfs"]], {"get": True})["enable"]
    call("service.update", "nfs", {"enable": True})
    try:
        yield
    finally:
        call("service.control", "STOP", "nfs", job=True)
        call("service.update", "nfs", {"enable": enable})


@contextlib.contextmanager
def nfs_share(path, enabled):
    share = call("sharing.nfs.create", {"path": path, "enabled": enabled})
    try:
        yield share
    finally:
        call("sharing.nfs.delete", share["id"])


def reimport(pool):
    ssh(f"zpool export {pool['name']}")
    assert call("pool.get_instance", pool["id"])["status"] == "OFFLINE"
    call("pool.reimport", pool["id"], job=True)
    assert call("pool.get_instance", pool["id"])["status"] == "ONLINE"


@pytest.mark.parametrize(
    "share_enabled, dataset_data, locked, nfs_started",
    (
        (False, {}, False, False),
        # A passphrase-encrypted dataset has no key in the database, so a reimport leaves it locked.
        (
            True,
            {
                "encryption": True,
                "inherit_encryption": False,
                "encryption_options": {"generate_key": False, "passphrase": "12345678"},
            },
            True,
            False,
        ),
        (True, {}, False, True),
    ),
)
def test_reimport_starts_nfs_only_for_enabled_unlocked_share(
    nfs_service, share_enabled, dataset_data, locked, nfs_started
):
    with another_pool() as pool:
        with dataset("share", dataset_data, pool=pool["name"]) as ds:
            with nfs_share(f"/mnt/{ds}", share_enabled) as share:
                call("service.control", "STOP", "nfs", job=True)

                reimport(pool)

                assert call("sharing.nfs.get_instance", share["id"])["locked"] is locked
                assert call("service.started", "nfs") is nfs_started


def test_reimport_sets_immutable_flag_on_locked_dataset_under_moved_parent():
    with another_pool() as pool:
        with dataset("parent", pool=pool["name"]) as parent:
            with dataset(
                "parent/locked",
                {
                    "encryption": True,
                    "inherit_encryption": False,
                    "encryption_options": {"generate_key": False, "passphrase": "12345678"},
                },
                pool=pool["name"],
            ):
                ssh(f"zfs set mountpoint=/{pool['name']}/moved {parent}")
                # The file keeps the mountpoint directory in the parent dataset after the export.
                ssh(f"zfs unmount {parent}/locked")
                ssh(f"touch /mnt/{pool['name']}/moved/locked/file")

                reimport(pool)

                assert ssh(f"zfs get -H -o value mountpoint {parent}").strip() == f"/mnt/{parent}"
                # The passphrase dataset stays locked, so this path is a plain directory in the parent dataset.
                # Without the immutable flag, writes to it go into the parent dataset, not into the locked one.
                assert "IMMUTABLE" in call("filesystem.stat", f"/mnt/{parent}/locked")["attributes"]


@pytest.mark.parametrize("autostart", [True, False])
def test_reimport_starts_only_autostart_vm(autostart):
    with another_pool() as pool:
        with (
            mock(
                "vm.query",
                declaration=f"""
                    from middlewared.api.current import *
                    from middlewared.utils.filter_list import filter_list

                    def mock(self, filters=None, options=None):
                        vm = VMEntry.model_construct(
                            id=1,
                            name="test-vm",
                            autostart={autostart},
                            devices=[
                                VMDeviceEntry.model_construct(
                                    id=1,
                                    vm=1,
                                    order=1,
                                    attributes=VMRAWDevice.model_construct(
                                        dtype="RAW", path="/mnt/{pool["name"]}/disk.raw"
                                    ),
                                ),
                            ],
                        )
                        return filter_list([vm], filters, model=VMEntry)
                """,
            ),
            mock("vm.status", declaration=model_mock('VMStatus.model_construct(state="STOPPED")')),
            mock("vm.start", declaration=marker_mock("/tmp/test-vm-start")),
        ):
            ssh("rm -f /tmp/test-vm-start")

            reimport(pool)

            if autostart:
                call("filesystem.stat", "/tmp/test-vm-start")
            else:
                ssh("test ! -f /tmp/test-vm-start")


@pytest.fixture(scope="module")
def image():
    configure_bridge()
    return resolve_image(ALPINE_IMAGE_NAME)


@pytest.mark.parametrize("autostart", [True, False])
def test_reimport_starts_only_autostart_container(image, autostart):
    with another_pool() as pool:
        with container(image, options={"pool": pool["name"], "autostart": autostart}) as c:
            reimport(pool)

            state = call("container.get_instance", c["id"])["status"]["state"]
            if autostart:
                assert state == "RUNNING"
            else:
                assert state == "STOPPED"
