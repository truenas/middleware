import json

import pytest

from middlewared.test.integration.utils import call, ssh


@pytest.fixture(scope="module")
def lsblk_disks():
    return {
        disk["name"]: disk
        for disk in json.loads(ssh("lsblk -J -b -d -o NAME,TYPE,SIZE,ROTA,LOG-SEC"))["blockdevices"]
        if disk["type"] == "disk" and not disk["name"].startswith(("sr", "md", "dm-", "loop", "zd"))
    }


def test_get_info_disk(lsblk_disks):
    disks = call("device.get_info", {"type": "DISK"})

    assert set(disks) == set(lsblk_disks)
    for name, disk in disks.items():
        assert disk["name"] == name
        assert disk["size"] == lsblk_disks[name]["size"]
        assert disk["mediasize"] == lsblk_disks[name]["size"]
        assert disk["blocks"] == lsblk_disks[name]["size"] // 512
        assert disk["sectorsize"] == lsblk_disks[name]["log-sec"]
        assert (disk["type"] == "HDD") == lsblk_disks[name]["rota"]
        assert disk["parts"] == []


def test_get_info_disk_serials_only():
    disks = call("device.get_info", {"type": "DISK"})

    serials = call("device.get_info", {"type": "DISK", "serials_only": True})

    assert serials == {name: disk["serial"] for name, disk in disks.items()}


def test_get_info_disk_partitions():
    boot_disk = call("boot.get_disks")[0]
    lsblk_parts = json.loads(ssh(f"lsblk -J -b -o NAME,PARTUUID,PARTTYPE,PARTN,SIZE,START /dev/{boot_disk}"))[
        "blockdevices"
    ][0]["children"]

    parts = call("device.get_info", {"type": "DISK", "get_partitions": True})[boot_disk]["parts"]

    assert [
        {
            "name": part["name"],
            "disk": part["disk"],
            "path": part["path"],
            "partition_number": part["partition_number"],
            "partition_uuid": part["partition_uuid"],
            "partition_type": part["partition_type"],
            "start": part["start"],
            "size": part["size"],
        }
        for part in parts
    ] == [
        {
            "name": part["name"],
            "disk": boot_disk,
            "path": f"/dev/{boot_disk}",
            "partition_number": part["partn"],
            "partition_uuid": part["partuuid"],
            "partition_type": part["parttype"],
            "start": part["start"] * 512,
            "size": part["size"],
        }
        for part in lsblk_parts
    ]


def test_get_info_serial():
    serials = call("device.get_info", {"type": "SERIAL"})

    choices = call("system.advanced.serial_port_choices")
    for serial in serials:
        assert serial["name"] in choices


def test_get_disk():
    boot_disk = call("boot.get_disks")[0]

    assert call("device.get_disk", boot_disk) == call("device.get_disks")[boot_disk]


def test_get_disk_missing():
    assert call("device.get_disk", "nosuchdisk") is None


def test_trigger_udev_events_missing_device():
    call("device.trigger_udev_events", "/dev/nosuchdisk")

    assert "Failed to trigger udev events: Failed to open the device '/dev/nosuchdisk'" in ssh(
        "grep 'Failed to trigger udev events' /var/log/middlewared.log | tail -n 1"
    )
