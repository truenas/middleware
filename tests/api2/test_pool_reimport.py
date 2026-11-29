import contextlib

import pytest

from assets.unlock_restart import marker_mock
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


@pytest.mark.parametrize("autostart", [True, False])
def test_reimport_starts_only_autostart_vm(autostart):
    with another_pool() as pool:
        vm = {
            "id": 1,
            "name": "test-vm",
            "autostart": autostart,
            "devices": [{"attributes": {"dtype": "RAW", "path": f"/mnt/{pool['name']}/disk.raw"}}],
        }
        with (
            mock(
                "vm.query",
                declaration=f"""
                    def mock(self, filters=None, options=None):
                        from middlewared.utils.filter_list import filter_list
                        return filter_list([{vm!r}], filters)
                """,
            ),
            mock("vm.status", return_value={"state": "STOPPED"}),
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
