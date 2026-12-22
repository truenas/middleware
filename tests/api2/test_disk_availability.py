import pytest

from truenas_api_client import ValidationErrors
from middlewared.test.integration.assets.disk import fake_disks
from middlewared.test.integration.assets.pool import another_pool
from middlewared.test.integration.utils import call
from middlewared.test.integration.utils.mock import mock


def test_details_both():
    details = call("disk.details")
    assert set(details) == {"used", "unused"}
    used = {d["name"] for d in details["used"]}
    unused = {d["name"] for d in details["unused"]}
    assert used & unused == set()
    assert set(call("boot.get_disks")) <= used
    assert all(d["imported_zpool"] is None and d["exported_zpool"] is None for d in details["unused"])
    assert all(d["partitions"] == [] for d in details["used"] + details["unused"])


@pytest.mark.parametrize("type_", ["USED", "UNUSED"])
def test_details_type(type_):
    details = call("disk.details", {"type": type_})
    assert details == call("disk.details")[type_.lower()]


def test_get_used_with_partitions():
    used = call("disk.get_used", True)
    boot_disk = next(d for d in used if d["name"] == call("boot.get_disks")[0])
    assert boot_disk["imported_zpool"] == "boot-pool"
    assert boot_disk["partitions"]
    assert boot_disk["devname"] == boot_disk["name"]


def test_get_unused_with_partitions():
    name = call("disk.get_unused")[0]["name"]
    call("disk.format", name)
    try:
        unused = {d["name"]: d for d in call("disk.get_unused", True)}
        assert unused[name]["partitions"] == call("disk.list_partitions", name)
        assert unused[name]["partitions"]
    finally:
        call("disk.wipe", name, "QUICK", job=True)


def test_details_exported_pool():
    with another_pool() as pool:
        name = call("disk.query", [["pool", "=", pool["name"]]], {"get": True, "extra": {"pools": True}})["name"]
        call("pool.export", pool["id"], job=True)
        try:
            disk = next(d for d in call("disk.get_used") if d["name"] == name)
            assert disk["imported_zpool"] is None
            assert disk["exported_zpool"] == pool["name"]
            assert name not in {d["name"] for d in call("disk.get_unused")}
        finally:
            call("pool.import_pool", {"guid": pool["guid"]}, job=True)


def test_details_duplicate_serials_and_sizeless_disk():
    disks = call("device.get_disks")
    unused = call("disk.get_unused")[0]["name"]
    clone = {**disks[unused], "name": "sdclone"}
    sizeless = {**disks[unused], "name": "sdsizeless", "serial": "SIZELESS", "size": None}
    with mock("device.get_disks", return_value={**disks, "sdclone": clone, "sdsizeless": sizeless}):
        details = {d["name"]: d for d in call("disk.get_unused")}

    assert "sdsizeless" not in details
    assert details[unused]["duplicate_serial"] == ["sdclone"]
    assert details["sdclone"]["duplicate_serial"] == [unused]
    assert all(d["duplicate_serial"] == [] for n, d in details.items() if n not in (unused, "sdclone"))


def test_get_reserved():
    reserved = call("disk.get_reserved")
    assert set(call("boot.get_disks")) <= set(reserved)
    assert set(call("pool.get_disks")) <= set(reserved)
    assert not set(d["name"] for d in call("disk.get_unused")) & set(reserved)


def test_check_disks_availability_missing_disk():
    with pytest.raises(ValidationErrors) as ve:
        call(
            "pool.create",
            {
                "name": "unavailable",
                "topology": {"data": [{"type": "STRIPE", "disks": ["nonexistent"]}]},
            },
            job=True,
        )

    assert ve.value.errors[0].attribute == "pool_create.topology"
    assert ve.value.errors[0].errmsg == "The following disks were not found in system: nonexistent."


def test_check_disks_availability_used_disk():
    boot_disk = call("boot.get_disks")[0]
    with pytest.raises(ValidationErrors) as ve:
        call(
            "pool.create",
            {
                "name": "unavailable",
                "topology": {"data": [{"type": "STRIPE", "disks": [boot_disk]}]},
            },
            job=True,
        )

    assert ve.value.errors[0].errmsg == f"The following disks are already in use: {boot_disk}."


def test_check_disks_availability_duplicate_serials():
    unused = call("disk.get_unused")[0]
    with fake_disks({"sdclone": {"serial": unused["serial"], "lunid": unused["lunid"]}}):
        with pytest.raises(ValidationErrors) as ve:
            call(
                "pool.create",
                {
                    "name": "unavailable",
                    "topology": {"data": [{"type": "MIRROR", "disks": [unused["name"], "sdclone"]}]},
                },
                job=True,
            )

    names = ", ".join(sorted([unused["name"], "sdclone"]))
    assert ve.value.errors[0].errmsg == f"Disks have duplicate serial numbers: '{unused['serial']}' ({names})."
