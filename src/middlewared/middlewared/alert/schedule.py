from abc import ABC, abstractmethod
from datetime import UTC, datetime, timedelta


class BaseSchedule(ABC):
    @abstractmethod
    def should_run(self, now: datetime, last_run: datetime) -> bool:
        ...


class IntervalSchedule(BaseSchedule):
    def __init__(self, interval: timedelta):
        self.interval = interval

    def should_run(self, now: datetime, last_run: datetime) -> bool:
        return now >= last_run + self.interval


class CrontabSchedule(BaseSchedule):
    def __init__(self, hour: int):
        self.hour = hour

    def should_run(self, now: datetime, last_run: datetime) -> bool:
        if last_run == datetime.min:
            return True

        # `now` and `last_run` are naive UTC. astimezone() gives the local time with the offset that applies at that
        # time, so the hour is also correct near a change to or from daylight saving time.
        local_now = now.replace(tzinfo=UTC).astimezone()
        local_last_run = last_run.replace(tzinfo=UTC).astimezone()
        return local_now.hour == self.hour and local_last_run.date() != local_now.date()
