from __future__ import annotations

import asyncio
from contextlib import suppress
from dataclasses import replace
import time
from typing import TYPE_CHECKING

from truenas_pymetrics.collectors import CollectorSpec, Options, Sample
from truenas_pymetrics.log import RepeatLog
from truenas_pymetrics.sources import Source
from truenas_pymetrics.state import CollectorState
from truenas_pymetrics.store import natural_key

from middlewared.api.current import (
    MetricsLive,
    MetricsLiveEntity,
    MetricsLiveEventSourceArgs,
    MetricsLiveEventSourceEvent,
)
from middlewared.event import EventSource
from middlewared.service import ValidationErrors

from .collectors import find_collector, ignored_interfaces
from .names import container_names

if TYPE_CHECKING:
    from middlewared.main import Middleware

__all__ = ("MetricsLiveEventSource",)


class LiveReader:
    """Reads the current values of a collector for one subscription."""

    def __init__(
        self, collector: CollectorSpec, arg: MetricsLiveEventSourceArgs, options: Options, middleware: Middleware
    ) -> None:
        self.middleware = middleware
        self.collector = collector
        self.source = Source(collector, options)
        self.state = CollectorState(collector)
        self.keys = None if arg.entities is None else tuple(dict.fromkeys(arg.entities))
        self.indexes = {field: collector.index(field) for field in arg.fields}

    def read(self) -> MetricsLive:
        reading = self.source.read()
        # The time of a reading is monotonic
        ts = time.time() - (time.monotonic() - reading.time)
        # An entity that comes back can have the same totals as before, so it always counts as started again
        samples, resets = self.state.update(round(ts), reading.time, reading.samples, lambda key: True)
        started_again = frozenset(resets)
        if self.collector.name == "container":
            # The collector knows only the UUIDs
            names = container_names(self.middleware)
            samples = {key: replace(sample, name=names.get(key, key)) for key, sample in samples.items()}
        keys = sorted(samples, key=natural_key) if self.keys is None else self.keys
        return MetricsLive(
            ts=round(ts, 3),
            entities=[self.entity(key, samples.get(key), key in started_again) for key in keys],
        )

    def entity(self, key: str, sample: Sample | None, reset: bool) -> MetricsLiveEntity:
        return MetricsLiveEntity(
            key=key,
            name=None if sample is None else sample.name,
            fields={field: None if sample is None else sample.values[index] for field, index in self.indexes.items()},
            reset=reset,
        )


class MetricsLiveEventSource(EventSource[MetricsLiveEventSourceArgs]):
    """
    The current values of one collector. The names and the keys come from ``metrics.list``.

    The values come directly from the kernel, so they are newer than the ones of ``metrics.query``, and they are also
    there when the metrics service does not run. The first event comes at once, and the next ones follow after each
    ``interval``.

    The rules of ``metrics.query`` for rates apply here too. Each event has its own time, and there is no rate to the
    event before when ``reset`` is ``true``. A client can also use the last point of ``metrics.query`` as the event
    before, but not for the fields of a disk with the unit ``ms`` and not for ``intr`` of the collector ``system``.

    ``pool_usage`` and ``disk_temperature`` are only in ``metrics.query``, because their reads can wait for the disks.

    The name of an event can have at most 1,024 characters, which is enough for the keys of about 15 disks. Leave out
    ``entities`` to get more. The collector ``arc`` has more fields than one name can have, so use a second subscription
    for the rest.

    Example of a name:

    .. code:: text

        metrics.live:{"collector": "cpu", "entities": ["cpu"], "fields": ["user", "system", "idle"], "interval": 2}
    """

    args = MetricsLiveEventSourceArgs
    event = MetricsLiveEventSourceEvent
    roles = ["METRICS_READ"]

    async def run(self) -> None:
        reader = await self.middleware.run_in_thread(self.create_reader)
        log = RepeatLog(self.middleware.logger)
        try:
            while not self._cancel.is_set():
                try:
                    await self.middleware.run_in_thread(self.send_values, reader)
                except Exception as error:
                    log.error(
                        type(error).__name__, "Cannot read the current values of %s: %r", self.arg.collector, error
                    )
                # A subscription uses a thread only while it reads
                with suppress(TimeoutError):
                    await asyncio.wait_for(self._cancel.wait(), self.arg.interval)
        finally:
            await self.middleware.run_in_thread(reader.source.close)

    def create_reader(self) -> LiveReader:
        verrors = ValidationErrors()
        collector = find_collector(verrors, "", self.arg.collector, self.arg.fields, peaks=False)
        if collector is not None and collector.runs_in == "early":
            verrors.add("collector", f"{collector.name} has no current values, because its read can take a minute")
        verrors.check()
        assert collector is not None
        options = Options(ignore_interfaces=frozenset(ignored_interfaces(self.middleware)))
        return LiveReader(collector, self.arg, options, self.middleware)

    def send_values(self, reader: LiveReader) -> None:
        values = reader.read()
        # A read can take long, and a new subscription with the same name has its own source
        if not self._cancel_sync.is_set():
            self.send_event("ADDED", fields=values.model_dump())
