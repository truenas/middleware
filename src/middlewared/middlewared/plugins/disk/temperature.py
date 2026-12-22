from __future__ import annotations

from datetime import datetime, timedelta
from time import time
from typing import TYPE_CHECKING, Any

from truenas_pydisk.info import Temperature

from middlewared.api.current import Alert, DiskTemperatureAggEntry, ReportingQuery

if TYPE_CHECKING:
    from middlewared.service import ServiceContext

TEMP_CACHE_AGE = 300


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
    # we only keep 7 days of historical data because we keep per second information
    # which adds up to lots of used disk space quickly depending on the size of the
    # system
    end = datetime.now()
    start = end - timedelta(days=min(days, 7))
    query = ReportingQuery(start=round(start.timestamp()), end=round(end.timestamp()))
    final = {}
    for disk in context.call_sync2(context.s.reporting.netdata_graph, "disktemp", query):
        # identifier looks like "sda | Type: HDD | Model: HUH721212AL4200 | Serial: aaa"
        # so we need to normalize it before checking if caller has specified it
        if disk.identifier is None or disk.aggregations is None:
            continue
        name = disk.identifier.split(" | ")[0].strip()
        if name in names:
            final[name] = DiskTemperatureAggEntry(
                min_=disk.aggregations.min.get("temperature_value", None),
                max_=disk.aggregations.max.get("temperature_value", None),
                avg=disk.aggregations.mean.get("temperature_value", None),
            )
    return final


async def temperature_alerts(context: ServiceContext, names: list[str]) -> list[Alert]:
    devices = {f"/dev/{i}" for i in names}
    return [
        alert
        for alert in await context.call2(context.s.alert.list)
        if alert.klass == "DiskTemperatureTooHot" and alert.args["device"] in devices
    ]
