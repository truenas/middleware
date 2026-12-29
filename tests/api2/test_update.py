import pytest

from auto_config import enterprise_tests, ha
from middlewared.service_exception import ValidationErrors
from middlewared.test.integration.utils import call, mock


@pytest.fixture(autouse=True)
def null_profile():
    profile = call("update.config_safe")["profile"]
    call("datastore.update", "system.update", 1, {"upd_profile": None})
    yield
    call("datastore.update", "system.update", 1, {"upd_profile": profile})


@pytest.fixture(scope="module")
def offline():
    with mock("network.general.can_perform_activity", return_value=False):
        yield


def test_update():
    # `update.config` should set the profile
    profile_setting = "DEVELOPER"  # default profile on nightly builds (including HA)
    original_config = call("update.config")
    assert original_config["profile"] == profile_setting

    if ha or enterprise_tests:
        with mock("update.profile_choices", return_value={profile_setting: {"available": True}}):
            # "DEVELOPER" profile not normally available on licensed systems
            updated_config = call("update.update", {})
    else:
        updated_config = call("update.update", {})
    assert updated_config == original_config


def test_update_invalid_profile():
    with pytest.raises(ValidationErrors, match="Invalid profile."):
        call("update.update", {"profile": "INVALID"})


def test_config_internal(offline):
    # `update.config_safe` should allow null profile
    config = call("update.config_safe")
    assert config["profile"] is None


def test_set_profile(offline):
    profile_setting = "GENERAL"
    call("update.set_profile", profile_setting)
    assert call("update.config")["profile"] == profile_setting


def test_migrate_mission_critical_profile():
    call("update.set_profile", "MISSION_CRITICAL")
    migration = [["name", "=", "middlewared.migration.0022_community_update_profile"]]
    call("datastore.delete", "system.migration", migration, {"ha_sync": False})
    call("keyvalue.set", "run_migration", True, {"ha_sync": False})
    call("migration.run")
    assert call("datastore.query", "system.migration", migration)
    # Licensed systems may use it
    expected = "MISSION_CRITICAL" if ha or enterprise_tests else "GENERAL"
    assert call("update.config_safe")["profile"] == expected
