import pytest

from middlewared.service_exception import ValidationErrors
from middlewared.test.integration.utils import call, ssh


@pytest.fixture(autouse=True)
def restore_resilver_config():
    config = call("pool.resilver.config")
    config.pop("id")
    try:
        yield
    finally:
        call("pool.resilver.update", config)


def test_pool_resilver_update():
    resilver = {
        "enabled": False,
        "begin": "18:00",
        "end": "09:00",
        "weekday": [1, 2, 3, 4, 5, 6, 7],
    }

    assert call("pool.resilver.update", resilver).items() > resilver.items()


def test_pool_resilver_update_writes_cron_schedule():
    call("pool.resilver.update", {"enabled": True, "begin": "19:30", "end": "05:15", "weekday": [1, 2, 3]})

    assert call("pool.resilver.config")["weekday"] == [1, 2, 3]
    cron = ssh("cat /etc/cron.d/middlewared")
    assert "30 19 * * * root" in cron
    assert "15 05 * * * root" in cron


def test_pool_resilver_update_without_weekdays():
    with pytest.raises(ValidationErrors) as ve:
        call("pool.resilver.update", {"weekday": []})

    assert ve.value.errors[0].attribute == "pool_resilver_update.weekday"
    assert ve.value.errors[0].errmsg == "At least one weekday should be selected"


def test_pool_resilver_update_without_changes_keeps_cron():
    config = call("pool.resilver.config")
    config.pop("id")
    ssh("echo '# resilver test marker' >> /etc/cron.d/middlewared")
    try:
        assert call("pool.resilver.update", config) == call("pool.resilver.config")
        assert "# resilver test marker" in ssh("cat /etc/cron.d/middlewared")
    finally:
        call("service.control", "RESTART", "cron", job=True)
