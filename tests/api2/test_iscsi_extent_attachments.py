import pytest

from assets.websocket.service import ensure_service_started
from middlewared.test.integration.assets.iscsi import iscsi_extent_target
from middlewared.test.integration.assets.pool import another_pool, dataset
from middlewared.test.integration.utils import call, ssh

POOL_NAME = "test_iscsi_extent"
EXTENT_TYPES = pytest.mark.parametrize(
    "dataset_data,extent_type",
    [({"type": "VOLUME", "volsize": 1048576}, "DISK"), ({}, "FILE")],
    ids=["zvol", "file"],
)


@pytest.fixture(scope="module")
def iscsitarget():
    with ensure_service_started("iscsitarget"):
        yield


def extent_data(extent_type, ds, name="attachment_extent"):
    if extent_type == "DISK":
        return {"name": name, "type": "DISK", "disk": f"zvol/{ds}"}
    return {"name": name, "type": "FILE", "path": f"/mnt/{ds}/ext.img", "filesize": 1048576}


def scst_device_exists(name):
    return ssh(f"test -e /sys/kernel/scst_tgt/devices/{name} && echo present || true").strip() == "present"


@EXTENT_TYPES
def test_pool_export_disables_extent_and_import_enables_it(iscsitarget, dataset_data, extent_type):
    with another_pool({"name": POOL_NAME}) as pool:
        with dataset("attached", dataset_data, pool=POOL_NAME) as ds:
            with iscsi_extent_target(extent_data(extent_type, ds), "attachment-target") as extent:
                assert scst_device_exists("attachment_extent")

                call("pool.export", pool["id"], job=True)

                assert call("iscsi.extent.get_instance", extent["id"])["enabled"] is False
                assert call("keyvalue.get", f"pool:{POOL_NAME}:enable_on_import") == {"iscsi": [extent["id"]]}
                assert not scst_device_exists("attachment_extent")

                call("pool.import_pool", {"guid": pool["guid"], "name": POOL_NAME}, job=True)

                assert call("iscsi.extent.get_instance", extent["id"])["enabled"] is True
                assert call("keyvalue.has_key", f"pool:{POOL_NAME}:enable_on_import") is False
                assert scst_device_exists("attachment_extent")


@EXTENT_TYPES
def test_pool_export_cascade_deletes_extent_and_orphan_target(iscsitarget, dataset_data, extent_type):
    with another_pool({"name": POOL_NAME}) as pool:
        with dataset("attached", dataset_data, pool=POOL_NAME) as ds:
            extent = call("iscsi.extent.create", extent_data(extent_type, ds))
            target = call("iscsi.target.create", {"name": "attachment-target"})
            call("iscsi.targetextent.create", {"target": target["id"], "extent": extent["id"], "lunid": 0})
            try:
                call("pool.export", pool["id"], {"cascade": True, "destroy": True}, job=True)

                assert call("iscsi.extent.query", [["id", "=", extent["id"]]]) == []
                assert call("iscsi.target.query", [["id", "=", target["id"]]]) == []
                assert not scst_device_exists("attachment_extent")
            finally:
                for te in call("iscsi.targetextent.query", [["extent", "=", extent["id"]]]):
                    call("iscsi.targetextent.delete", te["id"], True)
                if call("iscsi.target.query", [["id", "=", target["id"]]]):
                    call("iscsi.target.delete", target["id"])
                if call("iscsi.extent.query", [["id", "=", extent["id"]]]):
                    call("iscsi.extent.delete", extent["id"])


@EXTENT_TYPES
def test_pool_export_cascade_keeps_target_that_still_has_an_extent(iscsitarget, dataset_data, extent_type):
    with dataset("iscsi_kept", dataset_data) as kept_ds:
        with iscsi_extent_target(extent_data(extent_type, kept_ds), "attachment-target") as kept_extent:
            with another_pool({"name": POOL_NAME}) as pool:
                with dataset("attached", dataset_data, pool=POOL_NAME) as ds:
                    extent = call("iscsi.extent.create", extent_data(extent_type, ds, "exported_extent"))
                    target = call("iscsi.target.query", [["name", "=", "attachment-target"]], {"get": True})
                    call("iscsi.targetextent.create", {"target": target["id"], "extent": extent["id"], "lunid": 1})
                    try:
                        call("pool.export", pool["id"], {"cascade": True, "destroy": True}, job=True)

                        assert call("iscsi.extent.query", [["id", "=", extent["id"]]]) == []
                        assert call(
                            "iscsi.targetextent.query", [["target", "=", target["id"]]], {"select": ["extent"]}
                        ) == [{"extent": kept_extent["id"]}]
                        assert scst_device_exists("attachment_extent")
                    finally:
                        for te in call("iscsi.targetextent.query", [["extent", "=", extent["id"]]]):
                            call("iscsi.targetextent.delete", te["id"], True)
                        if call("iscsi.extent.query", [["id", "=", extent["id"]]]):
                            call("iscsi.extent.delete", extent["id"])


@EXTENT_TYPES
def test_dataset_lock_stops_extent_and_unlock_starts_it(iscsitarget, dataset_data, extent_type):
    with dataset(
        "iscsi_lock",
        {
            **dataset_data,
            "encryption": True,
            "inherit_encryption": False,
            "encryption_options": {"generate_key": False, "passphrase": "12345678"},
        },
    ) as ds:
        with iscsi_extent_target(extent_data(extent_type, ds), "attachment-target") as extent:
            assert scst_device_exists("attachment_extent")

            call("pool.dataset.lock", ds, job=True)

            assert call("iscsi.extent.get_instance", extent["id"])["locked"] is True
            assert not scst_device_exists("attachment_extent")

            call("pool.dataset.unlock", ds, {"datasets": [{"name": ds, "passphrase": "12345678"}]}, job=True)

            assert call("iscsi.extent.get_instance", extent["id"])["locked"] is False
            assert scst_device_exists("attachment_extent")


@EXTENT_TYPES
def test_dataset_attachments_lists_extent(dataset_data, extent_type):
    with dataset("iscsi_attachments", dataset_data) as ds:
        with iscsi_extent_target(extent_data(extent_type, ds), "attachment-target"):
            assert call("pool.dataset.attachments", ds) == [
                {"type": "iSCSI Extent", "service": "iscsitarget", "attachments": ["attachment_extent"]}
            ]
