from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import time
from typing import TYPE_CHECKING

from truenas_pymetrics.collectors import COLLECTORS, CollectorSpec, Options, Sample
from truenas_pymetrics.log import RepeatLog
from truenas_pymetrics.rates import busy_share, rate
from truenas_pymetrics.sources import Source
from truenas_pymetrics.state import CollectorState

from .collectors import ignored_interfaces, ups_server

if TYPE_CHECKING:
    from middlewared.main import Middleware

__all__ = ("Change", "LiveReader", "LiveValues", "RateReader", "live_options")

# The time between the first two reads of a caller that needs rates, in seconds
FIRST_WAIT = 1.0


@dataclass(frozen=True, slots=True, kw_only=True)
class LiveValues:
    """The values of a collector for one caller.

    ts is the time of the read since the epoch, and time is its monotonic time. resets has the keys of the entities
    whose totals started again since the read before."""

    ts: float
    time: float
    samples: dict[str, Sample]
    resets: frozenset[str]


@dataclass(frozen=True, slots=True, kw_only=True)
class Change:
    """Two reads of a collector that follow each other. A collector that cannot be read has no values."""

    collector: CollectorSpec
    old: LiveValues | None
    new: LiveValues | None

    def keys(self) -> list[str]:
        return [] if self.new is None else list(self.new.samples)

    def value(self, key: str, field: str) -> int | None:
        """Return the newest value of a field."""
        if self.new is None or key not in self.new.samples:
            return None
        return self.new.samples[key].values[self.collector.index(field)]

    def has_rates(self, key: str) -> bool:
        """Tell if the totals of an entity went on between the two reads."""
        if self.old is None or self.new is None or key in self.new.resets:
            return False
        return key in self.old.samples and key in self.new.samples

    def rate(self, key: str, *fields: str) -> float:
        """Return the rate of the sum of some totals per second. It is 0 when there is no rate."""
        if self.old is None or self.new is None or not self.has_rates(key):
            return 0
        old, new = self.old.samples[key].values, self.new.samples[key].values
        total = 0.0
        for index in map(self.collector.index, fields):
            part = rate(old[index], new[index], self.old.time, self.new.time)
            if part is None:
                return 0
            total += part
        return total

    def busy_percent(self, key: str) -> float:
        """Return the busy share of a CPU. It is 0 when there is none."""
        if self.old is None or self.new is None or not self.has_rates(key):
            return 0
        return (busy_share(self.old.samples[key].values, self.new.samples[key].values) or 0) / 10


def live_options(middleware: Middleware) -> Options:
    ups_host, ups_port, ups_identifier = ups_server(middleware.call_sync2(middleware.services.ups.config))
    return Options(
        ignore_interfaces=frozenset(ignored_interfaces(middleware)),
        ups_host=ups_host,
        ups_port=ups_port,
        ups_identifier=ups_identifier,
    )


class LiveReader:
    """Reads the current values of a collector for one caller. The collector is open until `close`."""

    def __init__(self, name: str, options: Options) -> None:
        self.collector = next(collector for collector in COLLECTORS if collector.name == name)
        self.source = Source(self.collector, options)
        self.state = CollectorState(self.collector)

    def read(self) -> LiveValues:
        reading = self.source.read()
        # The time of a reading is monotonic
        ts = time.time() - (time.monotonic() - reading.time)
        # An entity that comes back can have the same totals as before, so it always counts as started again
        samples, resets = self.state.update(round(ts), reading.time, reading.samples, lambda key: True)
        return LiveValues(ts=ts, time=reading.time, samples=samples, resets=frozenset(resets))

    def close(self) -> None:
        self.source.close()


class RateReader:
    """Reads the changes of some collectors for one caller. An error in one collector does not stop the others."""

    def __init__(self, middleware: Middleware, log: RepeatLog, names: Sequence[str]) -> None:
        options = live_options(middleware)
        self.readers = [LiveReader(name, options) for name in names]
        self.log = log
        self.before: dict[str, LiveValues] = {}

    def read(self) -> dict[str, Change]:
        """Return the change of each collector since the read before. The first call makes two reads."""
        if not self.before:
            self.read_all()
            time.sleep(FIRST_WAIT)
        return self.read_all()

    def read_all(self) -> dict[str, Change]:
        changes = {}
        for reader in self.readers:
            name = reader.collector.name
            new = None
            try:
                new = reader.read()
            except Exception as error:
                self.log.error((name, type(error)), "Cannot read the current values of %s: %r", name, error)
            changes[name] = Change(collector=reader.collector, old=self.before.get(name), new=new)
            if new is not None:
                self.before[name] = new
        return changes

    def close(self) -> None:
        for reader in self.readers:
            reader.close()
