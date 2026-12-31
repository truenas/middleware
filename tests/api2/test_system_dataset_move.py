# Why SSH: the API hides the datasets and snapshots under .system, and it has no call that writes a file there. The
# tests also limit the space on the boot pool.
"""
Tests of a move of the system dataset to another pool. `test_history_survives_a_system_dataset_move` in test_metrics.py
covers the services that use it.
"""

from contextlib import contextmanager

import pytest
from truenas_api_client import ClientException, ValidationErrors

from middlewared.test.integration.assets.pool import another_pool
from middlewared.test.integration.utils import call, client, pool, ssh

SYSTEM_DATASET = "/var/db/system"
MIB = 1024 * 1024


def zfs_get(prop, name):
    return ssh(f"zfs get -Hp -o value {prop} {name}").strip()


def mounted_pool():
    return call("filesystem.statfs", SYSTEM_DATASET)["source"].removesuffix("/.system")


def systems():
    """The pools that have a system dataset or a part of one."""
    names = ssh("zfs list -H -d 1 -o name").splitlines()
    return {name.removesuffix("/.system") for name in names if name.endswith("/.system")}


def unencrypted(name):
    """Whether nothing under .system is encrypted but the TrueSearch indexes, which always are on a data pool."""
    datasets = ssh(f"zfs get -H -r -t filesystem -o name,value encryption {name}/.system").splitlines()
    encrypted = {line.split("\t")[0] for line in datasets if line.split("\t")[1] != "off"}
    return encrypted <= {f"{name}/.system/truesearchd"}


def copy_snapshots():
    return [name for name in ssh("zfs list -H -t snapshot -o name").splitlines() if "/.system" in name]


def move(target):
    call("systemdataset.update", {"pool": target}, job=True)


@contextmanager
def files(**sizes):
    """Files with random data under the system dataset. The name of each one is the dataset that holds it."""
    paths = {f"{SYSTEM_DATASET}/{dataset}/move_test": size for dataset, size in sizes.items()}
    for path, size in paths.items():
        ssh(f"head -c {size} /dev/urandom > {path}; sync -f {path}")
    try:
        yield " ".join(paths)
    finally:
        ssh(f"rm -f {' '.join(paths)}")


@contextmanager
def space_on_boot_pool(size):
    """A boot pool with only `size` bytes for the system dataset."""
    boot_pool = call("boot.pool_name")
    if boot_pool in systems():
        size -= int(zfs_get("used", f"{boot_pool}/.system"))
    ssh(f"zfs set quota={int(zfs_get('used', boot_pool)) + size} {boot_pool}")
    try:
        yield boot_pool
    finally:
        ssh(f"zfs set quota=none {boot_pool}")


@pytest.mark.parametrize(
    "options",
    [
        {},
        {"encryption": True, "encryption_options": {"generate_key": True}},
        {"encryption": True, "encryption_options": {"passphrase": "passphrase"}},
    ],
    ids=["plain", "key", "passphrase"],
)
def test_move(options):
    with files(vm=5 * MIB, metrics=5 * MIB) as names, another_pool(options) as other:
        content = ssh(f"sha256sum {names}")
        try:
            for target in (other["name"], pool):
                source = mounted_pool()
                move(target)
                config = call("systemdataset.config")
                assert (config["pool"], config["path"], mounted_pool()) == (target, SYSTEM_DATASET, target)
                assert ssh(f"sha256sum {names}") == content
                assert source not in systems()
                assert copy_snapshots() == []
                assert unencrypted(target)
        finally:
            if mounted_pool() != pool:
                move(pool)


def test_move_with_the_dataset_of_netdata():
    """An upgraded system still has this dataset, but nothing mounts it."""
    name = ".system/netdata-move_test"
    ssh(f"zfs create -o mountpoint=legacy -o canmount=noauto {pool}/{name}")
    try:
        with another_pool() as other:
            try:
                for target in (other["name"], pool):
                    move(target)
                    assert zfs_get("mounted", f"{target}/{name}") == "no"
            finally:
                if mounted_pool() != pool:
                    move(pool)
    finally:
        ssh(f"zfs destroy {pool}/{name}")


def test_progress_of_a_move():
    progress = set()
    with another_pool() as other:
        try:
            # ZFS gives the progress once a second, so the copy must take longer
            with files(vm=3072 * MIB), client() as c:
                c.call(
                    "systemdataset.update",
                    {"pool": other["name"]},
                    job=True,
                    callback=lambda job: progress.add((job["progress"]["percent"], job["progress"]["description"])),
                )
        finally:
            if mounted_pool() != pool:
                move(pool)
    copying = {percent for percent, text in progress if text == f"Copying system dataset to {other['name']!r}"}
    assert any(5 < percent <= 55 for percent in copying), progress


def test_failed_move_changes_nothing():
    path = f"{SYSTEM_DATASET}/vm/move_test"
    with another_pool() as other:
        # The file needs little space on this pool and too much on the other one, so the copy fails when it is half done
        ssh(f"zfs set compression=off quota=200M {other['name']}")
        ssh(f"yes | head -c {400 * MIB} > {path}; sync -f {path}")
        try:
            before = call("systemdataset.config")
            with pytest.raises(ClientException, match="quota exceeded"):
                move(other["name"])
            assert call("systemdataset.config") == before
            assert mounted_pool() == pool
            assert other["name"] not in systems()
            assert copy_snapshots() == []
            assert call("service.started", "truenas_metrics")
        finally:
            ssh(f"rm -f {path}")


def test_move_to_boot_pool_without_space_for_the_metrics():
    with files(metrics=200 * MIB):
        rest = int(zfs_get("used", f"{pool}/.system")) - int(zfs_get("used", f"{pool}/.system/metrics"))
        with space_on_boot_pool(int(rest * 1.1) + 100 * MIB) as boot_pool:
            with pytest.raises(ValidationErrors, match="Insufficient disk space"):
                move(boot_pool)
            assert mounted_pool() == pool

            # The export of the last data pool does this. It must not fail because of the metrics.
            try:
                call("systemdataset.update", {"pool": None, "pool_exclude": pool}, job=True)
                assert mounted_pool() == call("systemdataset.config")["pool"] == boot_pool
                assert pool not in systems()
                assert "move_test" not in ssh(f"ls {SYSTEM_DATASET}/metrics")
                assert call("service.started", "truenas_metrics")
            finally:
                if mounted_pool() != pool:
                    move(pool)


def test_move_to_boot_pool_without_space():
    with files(vm=100 * MIB) as names:
        before = call("systemdataset.config")
        with space_on_boot_pool(50 * MIB):
            with pytest.raises(ValidationErrors, match="Insufficient disk space"):
                call("systemdataset.update", {"pool": None, "pool_exclude": pool}, job=True)
        assert call("systemdataset.config") == before
        assert mounted_pool() == pool
        assert int(ssh(f"stat -c %s {names}")) == 100 * MIB
