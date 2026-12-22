from datetime import timedelta
import threading
from unittest.mock import ANY

import pytest

from auto_config import pool_name
from middlewared.test.integration.assets.entitlements import entitled
from middlewared.test.integration.utils import call, client, ssh
from middlewared.test.integration.utils.mock import mock
from middlewared.test.integration.utils.mock_db import mock_table_contents
from middlewared.test.integration.utils.poll import poll
from middlewared.test.integration.utils.pytest import non_enterprise_test
from middlewared.test.integration.utils.time_utils import utc_now

SDA = {
    "name": "sda",
    "sectorsize": 512,
    "number": 2048,
    "subsystem": "scsi",
    "driver": "sd",
    "hctl": "5:0:0:0",
    "size": 8001563222016,
    "mediasize": 8001563222016,
    "vendor": "TM",
    "ident": "202509064119",
    "serial": "202509064119",
    "model": "D4_SSD",
    "descr": "D4_SSD",
    "lunid": "5000000000000001",
    "bus": "USB",
    "type": "SSD",
    "blocks": 15628053168,
    "serial_lunid": "202509064119_5000000000000001",
    "rotationrate": None,
    "stripesize": None,
    "parts": [],
    "dif": False,
}
SDA_IDENTIFIER = "{serial_lunid}202509064119_5000000000000001"


def test_disk_sync():
    with mock_table_contents(
        "storage.disk",
        [],
    ):
        with client() as c:
            received = []
            event = threading.Event()

            def append(type, **kwargs):
                received.append(kwargs)
                event.set()

            c.subscribe("disk.query", append)

            # added event

            with mock("disk.device_to_identifier", return_value=SDA_IDENTIFIER):
                with mock("device.get_disks", return_value={
                    "sda": SDA,
                }):
                    call("disk.sync", "sda")

            event.wait(10)
            assert received == [
                {
                    "collection": "disk.query",
                    "msg": "added",
                    "id": SDA_IDENTIFIER,
                    "fields": ANY,
                }
            ]
            assert received[0]["fields"]["name"] == "sda"

            # changed event

            received.clear()
            event.clear()

            with mock("disk.device_to_identifier", return_value=SDA_IDENTIFIER):
                with mock("device.get_disks", return_value={
                    "sdb": {**SDA, "name": "sdb"},
                }):
                    call("disk.sync", "sdb")

            event.wait(10)
            assert received == [
                {
                    "collection": "disk.query",
                    "msg": "changed",
                    "id": SDA_IDENTIFIER,
                    "fields": ANY,
                }
            ]
            assert received[0]["fields"]["name"] == "sdb"


def test_disk_sync_all():
    with mock_table_contents(
        "storage.disk",
        [],
    ):
        with client() as c:
            received = []
            event = threading.Event()

            def append(type, **kwargs):
                received.append(kwargs)
                event.set()

            c.subscribe("disk.query", append)

            # added event

            with mock("device.get_disks", return_value={
                "sda": SDA,
            }):
                call("disk.sync_all", job=True)

            event.wait(10)
            assert received == [
                {
                    "collection": "disk.query",
                    "msg": "added",
                    "id": SDA_IDENTIFIER,
                    "fields": ANY,
                }
            ]
            assert received[0]["fields"]["name"] == "sda"

            # changed event

            received.clear()
            event.clear()

            with mock("device.get_disks", return_value={
                "sdb": {**SDA, "name": "sdb"},
            }):
                call("disk.sync_all", job=True)

            event.wait(10)
            assert received == [
                {
                    "collection": "disk.query",
                    "msg": "changed",
                    "id": SDA_IDENTIFIER,
                    "fields": ANY,
                }
            ]
            assert received[0]["fields"]["name"] == "sdb"

            # removed event

            received.clear()
            event.clear()

            with mock("device.get_disks", return_value={}):
                call("disk.sync_all", job=True)

            event.wait(10)
            assert received == [
                {
                    "collection": "disk.query",
                    "msg": "removed",
                    "id": SDA_IDENTIFIER,
                }
            ]


def test_disk_sync_all_non_unique_identifiers():
    with mock_table_contents(
        "storage.disk",
        [],
    ):
        with mock("device.get_disks", return_value={
            "sda": SDA,
            "sdb": {
                "name": "sdb",
                "sectorsize": 512,
                "number": 2064,
                "subsystem": "scsi",
                "driver": "sd",
                "hctl": "5:0:0:1",
                "size": 4000787030016,
                "mediasize": 4000787030016,
                "vendor": "TM",
                "ident": SDA["ident"],
                "serial": SDA["serial"],
                "model": "D4_SSD",
                "descr": "D4_SSD",
                "lunid": SDA["lunid"],
                "bus": "USB",
                "type": "SSD",
                "blocks": 7814037168,
                "serial_lunid": SDA["serial_lunid"],
                "rotationrate": None,
                "stripesize": None,
                "parts": [],
                "dif": False,
            },
        }):
            call("disk.sync_all", job=True)

        disks = call("datastore.query", "storage.disk")
        # Only one disk will be present, we don't care about the other
        assert len(disks) == 1
        assert disks[0]["disk_identifier"] == SDA_IDENTIFIER
        # We also don't care about which of the disks with non-unique identifier will be present in the table
        assert disks[0]["disk_name"] in ["sda", "sdb"]


def test_disk_sync_skipped_on_backup():
    with mock_table_contents("storage.disk", []):
        with mock("failover.licensed", return_value=True):
            with mock("failover.status", return_value="BACKUP"):
                with mock("device.get_disks", return_value={"sda": SDA}):
                    assert call("disk.sync", "sda") is None
                    assert call("disk.sync_all", job=True) is None

        assert call("datastore.query", "storage.disk") == []


def test_disk_sync_unknown_disk():
    with mock_table_contents("storage.disk", []):
        with mock("device.get_disks", return_value={"sda": SDA}):
            call("disk.sync", "nonexistent")

        assert call("datastore.query", "storage.disk") == []


@non_enterprise_test
def test_disk_sync_expires_old_disk_with_same_name():
    with mock_table_contents(
        "storage.disk",
        [{"disk_identifier": "{serial}old", "disk_name": "sda"}],
    ):
        with mock("device.get_disks", return_value={"sda": SDA}):
            call("disk.sync", "sda")

        disks = {d["disk_identifier"]: d for d in call("datastore.query", "storage.disk")}
        assert set(disks) == {"{serial}old", SDA_IDENTIFIER}
        assert disks["{serial}old"]["disk_expiretime"] is not None
        assert disks[SDA_IDENTIFIER]["disk_expiretime"] is None
        assert disks[SDA_IDENTIFIER]["disk_sed"] is None


def test_disk_sync_sets_sed_flag_when_entitled():
    with mock_table_contents("storage.disk", []):
        with entitled("SED", True):
            with mock("disk.is_sed", args=["sda"], return_value=True):
                with mock("device.get_disks", return_value={"sda": SDA}):
                    call("disk.sync", "sda")

        assert call("datastore.query", "storage.disk")[0]["disk_sed"] is True


def test_disk_sync_dif_alert():
    with mock_table_contents("storage.disk", []):
        with mock("device.get_disks", return_value={"sda": {**SDA, "dif": True}}):
            call("disk.sync", "sda")

        assert [a["args"] for a in call("alert.list") if a["klass"] == "DifFormatted"] == ["sda"]

        with mock("device.get_disks", return_value={"sda": SDA}):
            call("disk.sync", "sda")

        assert [a for a in call("alert.list") if a["klass"] == "DifFormatted"] == []


def test_disk_sync_all_dif_alert():
    with mock_table_contents("storage.disk", []):
        with mock("device.get_disks", return_value={"sda": {**SDA, "dif": True}}):
            call("disk.sync_all", job=True)

        assert [a["args"] for a in call("alert.list") if a["klass"] == "DifFormatted"] == ["sda"]

        with mock("device.get_disks", return_value={"sda": SDA}):
            call("disk.sync_all", job=True)

        assert [a for a in call("alert.list") if a["klass"] == "DifFormatted"] == []


def test_disk_sync_all_removes_expired_and_unresolvable_disks():
    with mock_table_contents(
        "storage.disk",
        [
            {"disk_identifier": "{serial}expired", "disk_name": "sdx",
             "disk_expiretime": utc_now() - timedelta(days=1)},
            {"disk_identifier": "{serial}expiring", "disk_name": "sdx",
             "disk_expiretime": utc_now() + timedelta(days=1)},
            {"disk_identifier": "{uuid}11111111-1111-1111-1111-111111111111", "disk_name": "sda"},
            {"disk_identifier": "{devicename}sda", "disk_name": "sda"},
            {"disk_identifier": "{bogus}sda", "disk_name": "sda"},
            {"disk_identifier": "bogus", "disk_name": "sda"},
        ],
    ):
        with mock("device.get_disks", f"""
            def mock(self, get_partitions=False):
                from middlewared.api.current import DeviceDisk
                return {{"sda": DeviceDisk(**{SDA!r} | dict(parts=[{{
                    "name": "sda1",
                    "id": "sda1",
                    "path": "/dev/sda1",
                    "disk": "sda",
                    "fs_label": None,
                    "partition_type": "6a898cc3-1dd2-11b2-99a6-080020736631",
                    "partition_number": 1,
                    "partition_uuid": "11111111-1111-1111-1111-111111111111",
                    "start_sector": 2048,
                    "end_sector": 4095,
                    "start": 1048576,
                    "end": 2097151,
                    "size": 1048576,
                    "encrypted_provider": None,
                }}]))}}
        """):
            assert call("disk.sync_all", job=True) == "OK"

        disks = {d["disk_identifier"]: d for d in call("datastore.query", "storage.disk")}
        assert set(disks) == {
            "{serial}expiring",
            "{uuid}11111111-1111-1111-1111-111111111111",
            "{devicename}sda",
            "{bogus}sda",
            "bogus",
            SDA_IDENTIFIER,
        }
        assert disks[SDA_IDENTIFIER]["disk_expiretime"] is None
        for identifier, disk in disks.items():
            if identifier != SDA_IDENTIFIER:
                assert disk["disk_expiretime"] is not None, identifier


def test_disk_sync_all_with_zfs_guid():
    pool_disk = call("disk.query", [["pool", "=", pool_name]], {"get": True, "extra": {"pools": True}})
    call("datastore.update", "storage.disk", pool_disk["identifier"], {"disk_zfs_guid": None})
    try:
        assert call("disk.sync_all", {"zfs_guid": True}, job=True) == "OK"

        assert call(
            "datastore.query", "storage.disk", [["disk_identifier", "=", pool_disk["identifier"]]], {"get": True},
        )["disk_zfs_guid"] == pool_disk["zfs_guid"]
    finally:
        call("datastore.update", "storage.disk", pool_disk["identifier"], {"disk_zfs_guid": pool_disk["zfs_guid"]})


@pytest.mark.parametrize("stored_size", ["1", "bogus"])
def test_sync_size_if_changed(stored_size):
    name = call("disk.get_unused")[0]["name"]
    row = call("datastore.query", "storage.disk", [["disk_name", "=", name]], {"get": True})
    call("datastore.update", "storage.disk", row["disk_identifier"], {"disk_size": stored_size})
    try:
        call("disk.sync_size_if_changed", name)
        assert call(
            "datastore.query", "storage.disk", [["disk_identifier", "=", row["disk_identifier"]]], {"get": True},
        )["disk_size"] == row["disk_size"]
    finally:
        call("datastore.update", "storage.disk", row["disk_identifier"], {"disk_size": row["disk_size"]})


def test_sync_size_if_changed_unknown_disk():
    assert call("disk.sync_size_if_changed", "nonexistent") is None


def test_sync_size_if_changed_disk_not_in_database():
    name = call("disk.get_unused")[0]["name"]
    with mock_table_contents("storage.disk", []):
        assert call("disk.sync_size_if_changed", name) is None


def test_expiretime_datastore_events():
    name = call("disk.get_unused")[0]["name"]
    row = call("datastore.query", "storage.disk", [["disk_name", "=", name]], {"get": True})
    with client() as c:
        received = []
        event = threading.Event()

        def append(type, **kwargs):
            received.append(kwargs)
            event.set()

        c.subscribe("disk.query", append)

        try:
            call("datastore.update", "storage.disk", row["disk_identifier"], {"disk_expiretime": utc_now()})
            event.wait(10)
            assert received == [{"collection": "disk.query", "msg": "removed", "id": row["disk_identifier"]}]

            received.clear()
            event.clear()
            call("datastore.update", "storage.disk", row["disk_identifier"], {"disk_expiretime": utc_now()})
            call("datastore.update", "storage.disk", row["disk_identifier"], {"disk_description": "Expired"})
            assert not event.wait(2)
        finally:
            received.clear()
            event.clear()
            call("datastore.update", "storage.disk", row["disk_identifier"], {
                "disk_expiretime": None, "disk_description": row["disk_description"],
            })

        event.wait(10)
        assert received == [{
            "collection": "disk.query",
            "msg": "added",
            "id": row["disk_identifier"],
            "fields": ANY,
        }]
        assert received[0]["fields"]["name"] == name


def test_disk_sync_all_resets_kmip_password_of_expired_disk():
    with mock_table_contents(
        "storage.disk",
        [
            {"disk_identifier": "{serial}expired", "disk_name": "sdx", "disk_kmip_uid": "kmip-uid",
             "disk_expiretime": utc_now() - timedelta(days=1)},
        ],
    ):
        with mock("kmip.reset_sed_disk_password", """
            async def mock(self, disk_id, kmip_uid):
                with open("/tmp/reset_sed_disk_password", "w") as f:
                    f.write(f"{disk_id} {kmip_uid}")
        """):
            with mock("device.get_disks", return_value={}):
                assert call("disk.sync_all", job=True) == "OK"

            poll(
                lambda: ssh("cat /tmp/reset_sed_disk_password", check=False),
                condition=lambda content: content == "{serial}expired kmip-uid",
                timeout=10,
                message="kmip.reset_sed_disk_password was not called for the expired disk",
            )
            ssh("rm /tmp/reset_sed_disk_password")

        assert call("datastore.query", "storage.disk") == []
