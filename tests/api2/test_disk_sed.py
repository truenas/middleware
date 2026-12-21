import pytest
from truenas_pylicensed.features import LicenseFeature

from middlewared.service_exception import CallError, ValidationErrors
from middlewared.test.integration.assets.entitlements import entitled
from middlewared.test.integration.utils import call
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
def sed_entitled():
    with entitled(LicenseFeature.SED, True):
        yield


@pytest.fixture()
def sed_disk(disk):
    call("datastore.update", "storage.disk", disk["identifier"], {"disk_sed": True, "disk_passwd": ""})
    try:
        yield disk
    finally:
        call("datastore.update", "storage.disk", disk["identifier"], {"disk_sed": disk["sed"], "disk_passwd": ""})


def global_password(password):
    return mock(
        "system.advanced.sed_global_password",
        f"""
        def mock(self):
            from pydantic import Secret
            return Secret[str]({password!r})
    """,
    )


def mocked_sed_disk(disk, status, passwd=""):
    return mock(
        "disk.query",
        return_value=[
            {
                **disk,
                "sed": True,
                "sed_status": status,
                "sed_min_password_length": 0,
                "passwd": passwd,
                "kmip_uid": None,
                "real_name": disk["name"],
            }
        ],
    )


@pytest.mark.parametrize(
    "method,schema,options",
    [
        ("disk.reset_sed", "disk_reset_sed", {"psid": "PSID"}),
        ("disk.setup_sed", "disk_sed_setup", {}),
        ("disk.unlock_sed", "disk_sed_unlock", {}),
    ],
)
def test_sed_methods_require_license(disk, method, schema, options):
    with entitled(LicenseFeature.SED, False):
        with pytest.raises(ValidationErrors) as ve:
            call(method, {"name": disk["name"], **options})

    assert ve.value.errors[0].attribute == f"{schema}.name"
    assert ve.value.errors[0].errmsg == "System is not licensed for SED functionality."


def test_setup_sed_unknown_disk(sed_entitled):
    with pytest.raises(ValidationErrors) as ve:
        call("disk.setup_sed", {"name": "nonexistent"})

    assert ve.value.errors[0].errmsg == "'nonexistent' is not a valid disk"


def test_setup_sed_not_sed_disk(sed_entitled, disk):
    call("datastore.update", "storage.disk", disk["identifier"], {"disk_sed": False})

    with pytest.raises(ValidationErrors) as ve:
        call("disk.setup_sed", {"name": disk["name"]})

    assert ve.value.errors[0].errmsg == f"'{disk['name']}' is not a SED disk"


def test_setup_sed_wrong_status(sed_entitled, sed_disk):
    with pytest.raises(ValidationErrors) as ve:
        call("disk.setup_sed", {"name": sed_disk["name"]})

    assert ve.value.errors[0].errmsg == (f"'{sed_disk['name']}' SED status is not UNINITIALIZED (currently is NO_SED)")


def test_unlock_sed_wrong_status(sed_entitled, sed_disk):
    with pytest.raises(ValidationErrors) as ve:
        call("disk.unlock_sed", {"name": sed_disk["name"]})

    assert ve.value.errors[0].errmsg == f"'{sed_disk['name']}' SED status is not LOCKED (currently is NO_SED)"


def test_reset_sed_fails_on_non_sed_hardware(sed_entitled, sed_disk):
    with pytest.raises(CallError, match=f"Failed to reset SED disk '{sed_disk['name']}'"):
        call("disk.reset_sed", {"name": sed_disk["name"], "psid": "PSID"})


def test_setup_sed_without_password(sed_entitled, sed_disk):
    with mocked_sed_disk(sed_disk, "UNINITIALIZED"):
        with global_password(""):
            with pytest.raises(ValidationErrors) as ve:
                call("disk.setup_sed", {"name": sed_disk["name"]})

    assert ve.value.errors[0].attribute == "disk_sed_setup.password"
    assert ve.value.errors[0].errmsg == "Please specify a password to be used for setting up SED disk"


def test_setup_sed_password_too_long(sed_entitled, sed_disk):
    with mocked_sed_disk(sed_disk, "UNINITIALIZED"):
        with pytest.raises(ValidationErrors) as ve:
            call("disk.setup_sed", {"name": sed_disk["name"], "password": "x" * 33})

    assert ve.value.errors[0].attribute == "disk_sed_setup.password"
    assert ve.value.errors[0].errmsg == (
        f"The individual SED password is too long for disk '{sed_disk['name']}'. "
        "A SED password can have at most 32 characters."
    )


def test_setup_sed_fails_on_non_sed_hardware(sed_entitled, sed_disk):
    with mocked_sed_disk(sed_disk, "UNINITIALIZED"):
        with global_password("globalpass"):
            with pytest.raises(CallError, match=f"Failed to set up SED disk '{sed_disk['name']}' \\(got 'NO_SED'"):
                call("disk.setup_sed", {"name": sed_disk["name"]})


def test_unlock_sed_without_password(sed_entitled, sed_disk):
    with mocked_sed_disk(sed_disk, "LOCKED"):
        with global_password(""):
            with pytest.raises(ValidationErrors) as ve:
                call("disk.unlock_sed", {"name": sed_disk["name"]})

    assert ve.value.errors[0].attribute == "disk_sed_unlock.password"
    assert ve.value.errors[0].errmsg == "Please specify a password to be used for unlocking SED disk"


def test_unlock_sed_keeps_global_password(sed_entitled, sed_disk):
    with mocked_sed_disk(sed_disk, "LOCKED"):
        with global_password("globalpass"):
            assert call("disk.unlock_sed", {"name": sed_disk["name"], "password": "globalpass"}) is True

    row = call("datastore.query", "storage.disk", [["disk_identifier", "=", sed_disk["identifier"]]], {"get": True})
    assert row["disk_passwd"] == ""


def test_unlock_sed_saves_new_password(sed_entitled, sed_disk):
    with mocked_sed_disk(sed_disk, "LOCKED"):
        with global_password("globalpass"):
            assert call("disk.unlock_sed", {"name": sed_disk["name"], "password": "diskpass"}) is True

    row = call("datastore.query", "storage.disk", [["disk_identifier", "=", sed_disk["identifier"]]], {"get": True})
    assert row["disk_passwd"] == "diskpass"


def test_unlock_sed_replaces_disk_password(sed_entitled, sed_disk):
    with mocked_sed_disk(sed_disk, "LOCKED", passwd="oldpass"):
        assert call("disk.unlock_sed", {"name": sed_disk["name"], "password": "newpass"}) is True

    row = call("datastore.query", "storage.disk", [["disk_identifier", "=", sed_disk["identifier"]]], {"get": True})
    assert row["disk_passwd"] == "newpass"


def test_unlock_sed_with_disk_password(sed_entitled, sed_disk):
    with mocked_sed_disk(sed_disk, "LOCKED", passwd="oldpass"):
        assert call("disk.unlock_sed", {"name": sed_disk["name"]}) is True


@pytest.mark.parametrize(
    "status,expected",
    [
        ("UNINITIALIZED", [False, "{name}", "initial setup returned 'NO_SED'"]),
        ("LOCKED", [True, "{name}", None]),
        ("UNLOCKED", [False, "{name}", "unexpected sed_status 'UNLOCKED'"]),
    ],
)
def test_setup_sed_disk(disk, status, expected):
    result = call(
        "disk.setup_sed_disk",
        {
            "name": disk["name"],
            "real_name": disk["name"],
            "passwd": "",
            "global_passwd": "globalpass",
            "sed_status": status,
        },
    )
    assert result == [e.format(name=disk["name"]) if isinstance(e, str) else e for e in expected]


def test_setup_sed_disks_for_pool_non_sed(disk):
    with pytest.raises(ValidationErrors) as ve:
        call("disk.setup_sed_disks_for_pool", [disk["name"]], "pool_create.topology", True)

    assert ve.value.errors[0].attribute == "pool_create.topology"
    assert ve.value.errors[0].errmsg == f"Following disk(s) are not SED: '{disk['name']}'"


def test_setup_sed_disks_for_pool_skips_non_sed(disk):
    call("datastore.update", "storage.disk", disk["identifier"], {"disk_sed": False})
    assert call("disk.setup_sed_disks_for_pool", [disk["name"]], "pool_create.topology") is None


def test_setup_sed_disks_for_pool_failed_status(sed_disk):
    with mocked_sed_disk(sed_disk, "FAILED"):
        with pytest.raises(ValidationErrors) as ve:
            call("disk.setup_sed_disks_for_pool", [sed_disk["name"]], "pool_create.topology")

    assert ve.value.errors[0].errmsg == f"Failed to query status of '{sed_disk['name']}' SED disk(s)."


def test_setup_sed_disks_for_pool_no_global_password(sed_disk):
    with mocked_sed_disk(sed_disk, "UNINITIALIZED"):
        with global_password(""):
            with pytest.raises(ValidationErrors) as ve:
                call("disk.setup_sed_disks_for_pool", [sed_disk["name"]], "pool_create.topology")

    assert ve.value.errors[0].errmsg == (
        "Global SED password must be set when uninitialized or locked SED disks are being used in a pool"
    )


def test_setup_sed_disks_for_pool_global_password_too_long(sed_disk):
    with mocked_sed_disk(sed_disk, "UNINITIALIZED"):
        with global_password("x" * 33):
            with pytest.raises(ValidationErrors) as ve:
                call("disk.setup_sed_disks_for_pool", [sed_disk["name"]], "pool_create.topology")

    assert ve.value.errors[0].errmsg == (
        f"The global SED password is too long for disk '{sed_disk['name']}'. "
        "A SED password can have at most 32 characters."
    )


def test_setup_sed_disks_for_pool_setup_fails(sed_disk):
    with mocked_sed_disk(sed_disk, "UNINITIALIZED"):
        with global_password("globalpass"):
            with pytest.raises(ValidationErrors) as ve:
                call("disk.setup_sed_disks_for_pool", [sed_disk["name"]], "pool_create.topology")

    assert ve.value.errors[0].errmsg == (
        f"Failed to setup SED disk(s): {sed_disk['name']} (initial setup returned 'NO_SED')"
    )


def test_setup_sed_disks_for_pool_unlocks(sed_disk):
    with mocked_sed_disk(sed_disk, "LOCKED"):
        with global_password("globalpass"):
            assert call("disk.setup_sed_disks_for_pool", [sed_disk["name"]], "pool_create.topology") is None


def test_should_try_unlock():
    assert call("disk.should_try_unlock") is True
    assert call("disk.should_try_unlock", True) is True
    with mock("failover.status", return_value="BACKUP"):
        assert call("disk.should_try_unlock") is False
        assert call("disk.should_try_unlock", True) is True


def test_map_disks_to_passwd_without_passwords(disk):
    with global_password(""):
        assert call("disk.map_disks_to_passwd") == []


def test_map_disks_to_passwd(disk):
    call("datastore.update", "storage.disk", disk["identifier"], {"disk_passwd": "diskpass"})
    call("datastore.insert", "storage.disk", {"disk_identifier": "{serial}missing", "disk_name": "sdzz"})
    try:
        with global_password("globalpass"):
            disks = {d["name"]: d["passwd"] for d in call("disk.map_disks_to_passwd")}
            assert disks[disk["name"]] == "diskpass"
            assert "sdzz" not in disks
            assert set(disks.values()) == {"diskpass", "globalpass"}

            assert call("disk.map_disks_to_passwd", disk["name"]) == [{"name": disk["name"], "passwd": "diskpass"}]
    finally:
        call("datastore.delete", "storage.disk", "{serial}missing")
        call("datastore.update", "storage.disk", disk["identifier"], {"disk_passwd": ""})


def test_sed_unlock_all_nothing_to_unlock():
    with global_password(""):
        assert call("disk.sed_unlock_all") is None


def test_sed_unlock_all():
    with global_password("globalpass"):
        assert call("disk.sed_unlock_all") is True


def test_sed_unlock_all_on_backup():
    with mock("failover.status", return_value="BACKUP"):
        assert call("disk.sed_unlock_all") is None


def test_sed_unlock_impl(disk):
    with global_password("globalpass"):
        assert call("disk.sed_unlock_impl", disk["name"]) is True
        assert call("disk.sed_unlock_impl", "nonexistent") is None

    with mock("failover.status", return_value="BACKUP"):
        assert call("disk.sed_unlock_impl", disk["name"]) is None


def test_is_sed(disk):
    assert call("disk.is_sed", disk["name"]) is False


def test_sed_initial_setup(disk):
    assert call("disk.sed_initial_setup", disk["name"], "globalpass") == "NO_SED"


def test_sed_initial_setup_on_backup(disk):
    with mock("failover.licensed", return_value=True):
        with mock("failover.status", return_value="BACKUP"):
            assert call("disk.sed_initial_setup", disk["name"], "globalpass") is None
