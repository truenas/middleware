from datetime import datetime
import time

import pytest

from middlewared.alert.schedule import CrontabSchedule


@pytest.fixture
def los_angeles(monkeypatch):
    monkeypatch.setenv("TZ", "America/Los_Angeles")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


@pytest.mark.parametrize(
    "now, hour",
    [
        # 02:00 UTC on 8 March is 18:00 PST on 7 March, some hours before daylight saving time starts
        (datetime(2026, 3, 8, 2, 0), 18),
        # 08:30 UTC on 1 November is 01:30 PDT, before daylight saving time ends
        (datetime(2026, 11, 1, 8, 30), 1),
        (datetime(2026, 7, 1, 20, 0), 13),
    ],
)
def test_crontab_schedule_uses_the_local_hour(los_angeles, now, hour):
    last_run = datetime(2026, 1, 1)
    assert CrontabSchedule(hour).should_run(now, last_run)
    assert not CrontabSchedule((hour + 1) % 24).should_run(now, last_run)
