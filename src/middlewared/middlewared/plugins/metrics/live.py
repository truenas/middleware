from __future__ import annotations

import asyncio
from contextlib import suppress
from dataclasses import replace
from typing import TYPE_CHECKING, Any, Protocol

from truenas_pymetrics.collectors import Sample
from truenas_pymetrics.log import RepeatLog
from truenas_pymetrics.store import natural_key

from middlewared.api.base import dump
from middlewared.api.current import (
    ContainersMetricsEventSourceArgs,
    MetricsLive,
    MetricsLiveEntity,
    MetricsLiveEventSourceArgs,
    MetricsLiveEventSourceEvent,
    ReportingRealtimeEventSourceArgs,
)
from middlewared.event import EventSource
from middlewared.service import ValidationErrors

from .collectors import find_collector
from .names import container_names
from .sources import LiveReader, live_options

if TYPE_CHECKING:
    from middlewared.main import Middleware

__all__ = ("EventReader", "LiveEventSource", "MetricsLiveEventSource")


class EventReader(Protocol):
    """Reads the fields of the events for one subscription. None means that there is no event."""

    def read(self) -> dict[str, Any] | None: ...

    def close(self) -> None: ...


class LiveEventSource[
    A: MetricsLiveEventSourceArgs | ReportingRealtimeEventSourceArgs | ContainersMetricsEventSourceArgs
](EventSource[A]):
    """Sends the values of a reader at once and then after each interval. An error does not end the subscription."""

    async def run(self) -> None:
        try:
            reader = await self.middleware.run_in_thread(self.create_reader)
        except ValidationErrors as error:
            # `process` would log this mistake of a client as an error of the system
            await self.cancel()
            await self.unsubscribe_all(error)
            return
        log = RepeatLog(self.middleware.logger)
        try:
            while not self._cancel.is_set():
                try:
                    await self.middleware.run_in_thread(self.send_values, reader)
                except Exception as error:
                    log.error(type(error).__name__, "Cannot send %s: %r", self.name, error)
                # A subscription uses a thread only while it reads
                with suppress(TimeoutError):
                    await asyncio.wait_for(self._cancel.wait(), self.arg.interval)
        finally:
            await self.middleware.run_in_thread(reader.close)

    def create_reader(self) -> EventReader:
        raise NotImplementedError

    def send_values(self, reader: EventReader) -> None:
        fields = reader.read()
        # A read can take long, and a new subscription with the same name has its own reader
        if fields is not None and not self._cancel_sync.is_set():
            self.send_event("ADDED", fields=fields)


class MetricsLiveReader:
    """Reads the events of `metrics.live` for one subscription."""

    def __init__(self, middleware: Middleware, arg: MetricsLiveEventSourceArgs) -> None:
        self.middleware = middleware
        self.reader = LiveReader(arg.collector, live_options(middleware))
        self.keys = None if arg.entities is None else tuple(dict.fromkeys(arg.entities))
        self.indexes = {field: self.reader.collector.index(field) for field in arg.fields}

    def read(self) -> dict[str, Any]:
        values = self.reader.read()
        samples = values.samples
        if self.reader.collector.name == "container":
            # The collector knows only the UUIDs
            names = container_names(self.middleware)
            samples = {key: replace(sample, name=names.get(key, key)) for key, sample in samples.items()}
        keys = sorted(samples, key=natural_key) if self.keys is None else self.keys
        return dump(MetricsLive(
            ts=round(values.ts, 3),
            entities=[self.entity(key, samples.get(key), key in values.resets) for key in keys],
        ))

    def entity(self, key: str, sample: Sample | None, reset: bool) -> MetricsLiveEntity:
        return MetricsLiveEntity(
            key=key,
            name=None if sample is None else sample.name,
            fields={field: None if sample is None else sample.values[index] for field, index in self.indexes.items()},
            reset=reset,
        )

    def close(self) -> None:
        self.reader.close()


class MetricsLiveEventSource(LiveEventSource[MetricsLiveEventSourceArgs]):
    """
    The current values of one collector. The names and the keys come from ``metrics.list``.

    The values come directly from the kernel, or from the server of the UPS. They are thus newer than the ones of
    ``metrics.query``, and they are also there when the metrics service does not run. The first event comes at once, and
    the next ones follow after each ``interval``.

    The rules of ``metrics.query`` for rates apply here too. Each event has its own time, and there is no rate to the
    event before when ``reset`` is ``true``. A client can also use the last point of ``metrics.query`` as the event
    before, but not for the fields of a disk with the unit ``ms`` and not for ``intr`` of the collector ``system``.

    ``pool_usage`` and ``disk_temperature`` are only in ``metrics.query``, because their reads can wait for the disks.

    The name of an event can have at most 1,024 characters, which is enough for the keys of about 15 disks. Leave out
    ``entities`` to get more. The collectors ``arc``, ``pool_io`` and ``vdev_io`` have more fields than one name can
    have, so use a second subscription for the rest.

    Example of a name:

    .. code:: text

        metrics.live:{"collector": "cpu", "entities": ["cpu"], "fields": ["user", "system", "idle"], "interval": 2}
    """

    args = MetricsLiveEventSourceArgs
    event = MetricsLiveEventSourceEvent
    roles = ["METRICS_READ"]

    def create_reader(self) -> MetricsLiveReader:
        verrors = ValidationErrors()
        collector = find_collector(verrors, "", self.arg.collector, self.arg.fields, peaks=False)
        if collector is not None and collector.runs_in == "early":
            verrors.add("collector", f"{collector.name} has no current values, because its read can take a minute")
        verrors.check()
        return MetricsLiveReader(self.middleware, self.arg)
