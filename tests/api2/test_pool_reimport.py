import contextlib

import pytest

from middlewared.test.integration.assets.pool import another_pool, dataset
from middlewared.test.integration.utils import call, ssh

# A throwaway pool, so exporting it behind the back of the middleware can never touch a pool the system needs.
POOL_NAME = "test_reimport"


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
    with another_pool({"name": POOL_NAME}) as pool:
        with dataset("share", dataset_data, pool=POOL_NAME) as ds:
            with nfs_share(f"/mnt/{ds}", share_enabled) as share:
                call("service.control", "STOP", "nfs", job=True)

                ssh(f"zpool export {POOL_NAME}")
                assert call("pool.get_instance", pool["id"])["status"] == "OFFLINE"

                call("pool.reimport", pool["id"], job=True)

                assert call("pool.get_instance", pool["id"])["status"] == "ONLINE"
                assert call("sharing.nfs.get_instance", share["id"])["locked"] is locked
                assert call("service.started", "nfs") is nfs_started
