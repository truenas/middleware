from __future__ import annotations

import errno
from itertools import batched
from statistics import fmean
from time import time
from typing import TYPE_CHECKING, Any

from truenas_pydisk.info import Temperature
from truenas_pymetrics.rates import gauges

from middlewared.api.current import Alert, DiskTemperatureAggEntry, MetricsQuery
from middlewared.plugins.metrics.history import MAX_VALUES
from middlewared.service import CallError

if TYPE_CHECKING:
    from middlewared.service import ServiceContext

TEMP_CACHE_AGE = 300
# The longest time range of `temperature_agg` in days, and more points than it has samples
AGG_DAYS = 7
AGG_POINTS = 3000


def temperatures(
    context: ServiceContext,
    cache: dict[str, tuple[Temperature, float]],
    names: list[str],
    include_thresholds: bool,
) -> dict[str, Any]:
    now = time()
    rv: dict[str, Any] = {i: None for i in names}
    for i in context.call_sync2(context.s.disk.get_disks):
        try:
            temp, temp_time = cache[i.name]
            if now - temp_time > TEMP_CACHE_AGE:
                # cache time expired, grab a new temp
                cache[i.name] = (i.temp(), now)
        except KeyError:
            # no cache or disk not in cache
            cache[i.name] = (i.temp(), now)

        if not names or i.name in names:
            if include_thresholds:
                rv[i.name] = (cache[i.name][0].current, cache[i.name][0].critical)
            else:
                rv[i.name] = cache[i.name][0].current
    return rv


def temperature_agg(context: ServiceContext, names: list[str], days: int) -> dict[str, DiskTemperatureAggEntry]:
    now = int(time())
    # The history has the keys of the disks, because the name of a disk can change at each boot
    disks = {key: name for key, name in context.call_sync2(context.s.metrics.disk_names).items() if name in names}
    final = {}
    try:
        for keys in batched(disks, MAX_VALUES // AGG_POINTS):
            history = context.call_sync2(
                context.s.metrics.query,
                MetricsQuery(
                    collector="disk_temperature",
                    entities=list(keys),
                    fields=["temperature"],
                    start=now - min(max(days, 0), AGG_DAYS) * 86400,
                    end=now,
                    points=AGG_POINTS,
                ),
            )
            for series in history.entities:
                # The values are thousandths of a degree. A 0 is not a temperature.
                values = [value / 1000 for value in gauges(series.fields["temperature"]) if value]
                final[disks[series.key]] = DiskTemperatureAggEntry(
                    min_=min(values, default=None),
                    max_=max(values, default=None),
                    avg=fmean(values) if values else None,
                )
    except CallError as error:
        # The history is not available during a failover
        if error.errno != errno.EBUSY:
            context.logger.warning("Cannot read the temperatures of the disks: %s", error)
        return {}
    return final


async def temperature_alerts(context: ServiceContext, names: list[str]) -> list[Alert]:
    devices = {f"/dev/{i}" for i in names}
    return [
        alert
        for alert in await context.call2(context.s.alert.list)
        if alert.klass == "DiskTemperatureTooHot" and alert.args["device"] in devices
    ]
