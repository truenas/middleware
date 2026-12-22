import pytest

from auto_config import ha, pool_name
from middlewared.service_exception import ValidationError
from middlewared.test.integration.assets.entitlements import entitled
from middlewared.test.integration.utils import call, ssh
from middlewared.test.integration.utils.mock import mock


@pytest.fixture(scope="module")
def disk():
    name = call("disk.get_unused")[0]["name"]
    row = call("datastore.query", "storage.disk", [["disk_name", "=", name]], {"get": True})
    try:
        yield call("disk.query", [["name", "=", name]], {"get": True})
    finally:
        call("datastore.update", "storage.disk", row["disk_identifier"], row)


@pytest.fixture(scope="module")
def boot_disk():
    name = call("boot.get_disks")[0]
    row = call("datastore.query", "storage.disk", [["disk_name", "=", name]], {"get": True})
    try:
        yield call("disk.query", [["name", "=", name]], {"get": True})
    finally:
        call("datastore.update", "storage.disk", row["disk_identifier"], row)


def test_update_settings(disk):
    updated = call(
        "disk.update",
        disk["identifier"],
        {
            "description": "Test disk",
            "hddstandby": "10",
            "advpowermgmt": "127",
            "enclosure": {"number": 1, "slot": 5},
        },
    )
    assert updated["description"] == "Test disk"
    assert updated["hddstandby"] == "10"
    assert updated["advpowermgmt"] == "127"
    assert updated["enclosure"] == {"number": 1, "slot": 5}

    row = call("datastore.query", "storage.disk", [["disk_identifier", "=", disk["identifier"]]], {"get": True})
    assert row["disk_enclosure_slot"] == 1005
    assert row["disk_hddstandby"] == "10"
    assert row["disk_advpowermgmt"] == "127"

    updated = call(
        "disk.update",
        disk["identifier"],
        {
            "hddstandby": "300",
            "advpowermgmt": "DISABLED",
            "enclosure": None,
        },
    )
    assert updated["hddstandby"] == "300"
    assert updated["advpowermgmt"] == "DISABLED"
    assert updated["enclosure"] is None

    updated = call("disk.update", disk["identifier"], {"hddstandby": "ALWAYS ON"})
    assert updated["hddstandby"] == "ALWAYS ON"


def test_update_passwd_requires_sed_entitlement(disk):
    with entitled("SED", False):
        with pytest.raises(ValidationError) as ve:
            call("disk.update", disk["identifier"], {"passwd": "sekret"})

    assert ve.value.attribute == "disk_update.passwd"
    assert ve.value.errmsg == "This system is not licensed to use the SED feature."


def test_update_passwd(disk):
    with entitled("SED", True):
        updated = call("disk.update", disk["identifier"], {"passwd": "sekret"})

    assert "passwd" not in updated
    assert "kmip_uid" not in updated

    with_passwords = call(
        "disk.query",
        [["identifier", "=", disk["identifier"]]],
        {"get": True, "extra": {"passwords": True}},
    )
    assert with_passwords["passwd"] == "sekret"
    assert with_passwords["kmip_uid"] is None

    call("datastore.update", "storage.disk", disk["identifier"], {"disk_kmip_uid": "fake-kmip-uid"})

    call("disk.update", disk["identifier"], {"passwd": ""})

    row = call("datastore.query", "storage.disk", [["disk_identifier", "=", disk["identifier"]]], {"get": True})
    assert row["disk_passwd"] == ""
    assert row["disk_kmip_uid"] is None


def test_query_passwords_without_passwd(disk):
    other = call("disk.query", [["identifier", "!=", disk["identifier"]]], {"extra": {"passwords": True}})[0]
    assert other["passwd"] == ""


def test_query_sed_status(disk):
    call("datastore.update", "storage.disk", disk["identifier"], {"disk_sed": True})

    disks = {d["name"]: d for d in call("disk.query", [], {"extra": {"sed_status": True}})}
    assert disks[disk["name"]]["sed"] is True
    assert disks[disk["name"]]["sed_status"] == "NO_SED"
    assert disks[disk["name"]]["sed_min_password_length"] == 0

    other = next(d for d in disks.values() if d["name"] != disk["name"])
    assert other["sed_status"] is None
    assert other["sed_min_password_length"] is None

    without_extra = call("disk.query", [["identifier", "=", disk["identifier"]]], {"get": True})
    assert "sed_status" not in without_extra


def test_query_boot_disk_is_never_sed(boot_disk):
    call("datastore.update", "storage.disk", boot_disk["identifier"], {"disk_sed": True})

    result = call(
        "disk.query",
        [["identifier", "=", boot_disk["identifier"]]],
        {"get": True, "extra": {"sed_status": True}},
    )
    assert result["sed"] is False
    assert result["sed_status"] is None


def test_query_invalid_size(disk):
    call("datastore.update", "storage.disk", disk["identifier"], {"disk_size": "unknown"})

    assert call("disk.query", [["identifier", "=", disk["identifier"]]], {"get": True})["size"] is None


def test_query_pools(disk):
    disks = {d["name"]: d for d in call("disk.query", [], {"extra": {"pools": True}})}
    assert disks[disk["name"]]["pool"] is None
    assert disks[call("boot.get_disks")[0]]["pool"] == "boot-pool"
    assert pool_name in {d["pool"] for d in disks.values()}


def test_copy_settings(disk):
    call("disk.update", disk["identifier"], {"description": "", "hddstandby": "ALWAYS ON", "advpowermgmt": "DISABLED"})

    old = {"description": "Copied description", "hddstandby": "20", "advpowermgmt": "64", "serial": "ignored"}
    call("disk.copy_settings", old, {"identifier": disk["identifier"]}, False, False)
    unchanged = call("disk.get_instance", disk["identifier"])
    assert unchanged["description"] == ""
    assert unchanged["hddstandby"] == "ALWAYS ON"
    assert unchanged["advpowermgmt"] == "DISABLED"

    call("disk.copy_settings", old, {"identifier": disk["identifier"]}, True, True)
    copied = call("disk.get_instance", disk["identifier"])
    assert copied["description"] == "Copied description"
    assert copied["hddstandby"] == "20"
    assert copied["advpowermgmt"] == "64"


def test_check_clean(disk):
    call("disk.wipe", disk["name"], "QUICK", job=True)
    call("device.settle_udev_events")
    assert call("disk.check_clean", disk["name"]) is True

    call("disk.format", disk["name"])
    try:
        assert call("disk.check_clean", disk["name"]) is False
    finally:
        call("disk.wipe", disk["name"], "QUICK", job=True)


def test_configure_power_management():
    with mock(
        "disk.power_management",
        """
        async def mock(self, dev, disk=None):
            with open("/tmp/power_management", "a") as f:
                f.write(f"{dev} {disk['name']}\\n")
    """,
    ):
        ssh("truncate -s 0 /tmp/power_management")
        call("disk.configure_power_management")
        configured = ssh("cat /tmp/power_management; rm /tmp/power_management").splitlines()

    if ha:
        # An HA node is appliance hardware, and appliances skip power management.
        assert configured == []
    else:
        assert sorted(configured) == sorted(f"{d['name']} {d['name']}" for d in call("disk.query"))


def test_power_management_unknown_disk():
    assert call("disk.power_management", "nonexistent") is None
