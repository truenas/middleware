from concurrent.futures import ThreadPoolExecutor
import contextlib

import pytest

from middlewared.service_exception import ValidationErrors
from middlewared.test.integration.assets.iscsi import iscsi_extent, iscsi_target
from middlewared.test.integration.assets.pool import dataset, pool
from middlewared.test.integration.utils import call, poll


def test__iscsi_extent__disk_choices(request):
    with dataset("test zvol", {"type": "VOLUME", "volsize": 1048576}) as ds:
        # Make snapshots available for devices
        call(
            "pool.dataset.update_impl", {"name": ds, "zprops": {"snapdev": "visible"}}
        )
        call("pool.snapshot.create", {"dataset": ds, "name": "snap-1"})
        # udev creates the snapshot device symlink after the snapshot exists
        poll(
            lambda: call("iscsi.extent.disk_choices"),
            condition=lambda choices: choices == {
                f'zvol/{ds.replace(" ", "+")}': f'{ds} (1 MiB)',
                f'zvol/{ds.replace(" ", "+")}@snap-1': f'{ds}@snap-1 [ro]',
            },
            timeout=30,
            message="Snapshot device did not appear in iSCSI disk choices",
        )

        # Create new extent
        with iscsi_extent({
            "name": "test_extent",
            "type": "DISK",
            "disk": f"zvol/{ds.replace(' ', '+')}",
        }):
            # Verify that zvol is not available in iscsi disk choices
            assert call("iscsi.extent.disk_choices") == {
                f'zvol/{ds.replace(" ", "+")}@snap-1': f'{ds}@snap-1 [ro]',
            }
            # Verify that zvol is not availabe in VM disk choices
            # (and snapshot zvol is not available too as it is read-only)
            assert call("vm.device.disk_choices") == {}


def test__iscsi_extent__create_with_invalid_disk_with_whitespace(request):
    with dataset("test zvol", {
        "type": "VOLUME",
        "volsize": 1048576,
    }) as ds:
        with pytest.raises(ValidationErrors) as e:
            with iscsi_extent({
                "name": "test_extent",
                "type": "DISK",
                "disk": f"zvol/{ds}",
            }):
                pass

        assert str(e.value) == (
            f"[EINVAL] iscsi_extent_create.disk: Device '/dev/zvol/{ds}' for volume '{ds}' does not exist\n"
        )


@pytest.mark.parametrize("dataset_name,dataset_data,extent_data", [
    (
        "test zvol",
        {"type": "VOLUME", "volsize": 1048576},
        {"name": "test_extent", "type": "DISK", "disk": f"zvol/{pool}/test+zvol"},
    ),
    (
        "test_file",
        {},
        {"name": "test_extent", "type": "FILE", "path": f"/mnt/{pool}/test_file/extent", "filesize": 1048576},
    ),
])
def test__iscsi_extent__locked(dataset_name, dataset_data, extent_data):
    with dataset(dataset_name, {
        **dataset_data,
        "inherit_encryption": False,
        "encryption": True,
        "encryption_options": {"passphrase": "testtest"},
    }) as ds:
        with iscsi_extent(extent_data) as extent:
            assert not extent["locked"]

            call("pool.dataset.lock", ds, job=True)

            extent = call("iscsi.extent.get_instance", extent["id"])
            assert extent["locked"]


def test__iscsi_targetextent__concurrent_create():
    """Extents mapped to one target at the same time each get their own LUN"""
    with (
        dataset("targetextent") as ds,
        iscsi_target({"name": "concurrent"}) as target,
        contextlib.ExitStack() as stack,
    ):
        extents = [
            stack.enter_context(iscsi_extent({
                "name": f"concurrent{i}",
                "type": "FILE",
                "path": f"/mnt/{ds}/extent{i}",
                "filesize": 1048576,
            }, True, True))["id"]
            for i in range(8)
        ]

        def create(extent):
            return call("iscsi.targetextent.create", {"target": target["id"], "extent": extent})["lunid"]

        with ThreadPoolExecutor(len(extents)) as executor:
            lunids = list(executor.map(create, extents))

        assert sorted(lunids) == list(range(len(extents)))
