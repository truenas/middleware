from datetime import timedelta

import pytest

from auto_config import pool_name
from middlewared.service_exception import MatchNotFound
from middlewared.test.integration.utils import call
from middlewared.test.integration.utils.mock import mock
from middlewared.test.integration.utils.mock_db import mock_table_contents
from middlewared.test.integration.utils.time_utils import utc_now


DISK_TEMPLATE = {
    "disk_subsystem": "scsi",
    "disk_number": 2160,
    "disk_serial": "",
    "disk_lunid": None,
    "disk_size": "17179869184",
    "disk_description": "",
    "disk_transfermode": "Auto",
    "disk_hddstandby": "Always On",
    "disk_advpowermgmt": "Disabled",
    "disk_expiretime": None,
    "disk_enclosure_slot": None,
    "disk_passwd": "",
    "disk_model": "VBOX_HARDDISK",
    "disk_rotationrate": None,
    "disk_type": "HDD",
    "disk_kmip_uid": None,
    "disk_zfs_guid": None,
    "disk_bus": "ATA"
}


def test_does_not_set_zfs_guid_for_expired_disk():
    with mock_table_contents(
        "storage.disk",
        [
            {**DISK_TEMPLATE, "disk_identifier": "{serial}1", "disk_name": "sda", "disk_expiretime": utc_now()},
            {**DISK_TEMPLATE, "disk_identifier": "{serial}2", "disk_name": "sda"},
        ],
    ):
        with mock("pool.flatten_topology", return_value=[
            {"type": "DISK", "disk": "sda", "guid": "guid1"},
        ]):
            call("disk.sync_zfs_guid", {
                "topology": "MOCK",
            })

            assert call(
                "datastore.query", "storage.disk", [["disk_identifier", "=", "{serial}1"]], {"get": True},
            )["disk_zfs_guid"] is None
            assert call(
                "datastore.query", "storage.disk", [["disk_identifier", "=", "{serial}2"]], {"get": True},
            )["disk_zfs_guid"] == "guid1"


def test_does_not_return_expired_disks_with_same_guid():
    with mock_table_contents(
        "storage.disk",
        [
            {**DISK_TEMPLATE, "disk_identifier": "{serial}1", "disk_name": "sda", "disk_expiretime": utc_now(),
             "disk_zfs_guid": "guid1"},
            {**DISK_TEMPLATE, "disk_identifier": "{serial}2", "disk_name": "sda", "disk_zfs_guid": "guid1"},
        ]
    ):
        assert call("disk.disk_by_zfs_guid", "guid1")["identifier"] == "{serial}2"


def test_returns_latest_expired_disk_with_same_guid():
    with mock_table_contents(
        "storage.disk",
        [
            {**DISK_TEMPLATE, "disk_identifier": "{serial}1", "disk_name": "sda",
             "disk_expiretime": utc_now() - timedelta(days=2), "disk_zfs_guid": "guid1"},
            {**DISK_TEMPLATE, "disk_identifier": "{serial}2", "disk_name": "sda",
             "disk_expiretime": utc_now() - timedelta(days=1), "disk_zfs_guid": "guid1"},
            {**DISK_TEMPLATE, "disk_identifier": "{serial}3", "disk_name": "sda",
             "disk_expiretime": utc_now() - timedelta(days=3), "disk_zfs_guid": "guid1"},
        ]
    ):
        assert call("disk.disk_by_zfs_guid", "guid1")["identifier"] == "{serial}2"


def test_disk_by_zfs_guid_not_found():
    assert call("disk.disk_by_zfs_guid", "nonexistent") is None


@pytest.fixture()
def pool_disk():
    disk = call("disk.query", [["pool", "=", pool_name]], {"get": True, "extra": {"pools": True}})
    vdevs = call("pool.flatten_topology", call("pool.query", [["name", "=", pool_name]], {"get": True})["topology"])
    assert disk["zfs_guid"] in {v["guid"] for v in vdevs if v["type"] == "DISK"}
    call("datastore.update", "storage.disk", disk["identifier"], {"disk_zfs_guid": None})
    try:
        yield disk
    finally:
        call("datastore.update", "storage.disk", disk["identifier"], {"disk_zfs_guid": disk["zfs_guid"]})


def stored_zfs_guid(disk):
    return call("datastore.query", "storage.disk", [["disk_identifier", "=", disk["identifier"]]], {"get": True})[
        "disk_zfs_guid"
    ]


def test_sync_all_zfs_guid(pool_disk):
    call("disk.sync_all_zfs_guid")

    assert stored_zfs_guid(pool_disk) == pool_disk["zfs_guid"]


def test_sync_all_zfs_guid_logs_failures(pool_disk):
    with mock("pool.transform_topology", """
        def mock(self, *args):
            raise Exception("Topology failure")
    """):
        assert call("disk.sync_all_zfs_guid") is None

    assert stored_zfs_guid(pool_disk) is None


def test_sync_zfs_guid_without_topology(pool_disk):
    call("disk.sync_zfs_guid", {"name": pool_name, "topology": None})

    assert stored_zfs_guid(pool_disk) is None


def test_sync_zfs_guid_by_pool_name(pool_disk):
    call("disk.sync_zfs_guid", pool_name)

    assert stored_zfs_guid(pool_disk) == pool_disk["zfs_guid"]


def test_sync_zfs_guid_by_pool_id(pool_disk):
    call("disk.sync_zfs_guid", call("pool.query", [["name", "=", pool_name]], {"get": True})["id"])

    assert stored_zfs_guid(pool_disk) == pool_disk["zfs_guid"]


def test_sync_zfs_guid_unknown_pool_name():
    with pytest.raises(MatchNotFound):
        call("disk.sync_zfs_guid", "nonexistent")


def test_sync_zfs_guid_ignores_vdev_without_disk(pool_disk):
    with mock("pool.flatten_topology", return_value=[
        {"type": "DISK", "disk": None, "guid": pool_disk["zfs_guid"]},
    ]):
        call("disk.sync_zfs_guid", {"name": pool_name, "topology": "MOCK"})

    assert stored_zfs_guid(pool_disk) is None


def test_sync_zfs_guid_moves_guid_to_new_disk():
    with mock_table_contents(
        "storage.disk",
        [
            {**DISK_TEMPLATE, "disk_identifier": "{serial}1", "disk_name": "sda"},
            {**DISK_TEMPLATE, "disk_identifier": "{serial}2", "disk_name": "sdb", "disk_zfs_guid": "guid1"},
        ],
    ):
        with mock("pool.flatten_topology", return_value=[
            {"type": "DISK", "disk": "sda", "guid": "guid1"},
        ]):
            call("disk.sync_zfs_guid", {"name": pool_name, "topology": "MOCK"})

        disks = {d["disk_identifier"]: d["disk_zfs_guid"] for d in call("datastore.query", "storage.disk")}
        assert disks == {"{serial}1": "guid1", "{serial}2": None}
