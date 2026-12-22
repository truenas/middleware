from collections.abc import Mapping
from dataclasses import fields
import time

from truenas_pyipmi import sdr, sensors

from middlewared.service import Service
from middlewared.utils.filter_list import filter_list

from .utils import connect_bmc

RECORDS_TTL = 60 * 60


def format_number(value: float | None) -> str:
    return 'N/A' if value is None else f'{value:.2f}'


class IpmiSensorsService(Service):

    class Config:
        namespace = 'ipmi.sensors'
        private = True
        cli_namespace = 'service.ipmi.sensors'

    def __init__(self, middleware):
        super().__init__(middleware)
        self._expires = 0.0
        self._records: tuple[tuple[sdr.SensorRecord, ...], Mapping[int, sensors.Thresholds]] = ((), {})

    def records(self, fd: int) -> tuple[tuple[sdr.SensorRecord, ...], Mapping[int, sensors.Thresholds]]:
        """Return what the BMC knows about its sensors and the thresholds of each one by record ID.

        Reading this takes up to 4 seconds, and it only changes when someone changes a threshold or updates the BMC.
        """
        if time.monotonic() >= self._expires:
            records = sdr.read_records(fd)
            # Set the time last, because another thread uses the records as soon as the time is valid
            self._records = records, sensors.read_thresholds(fd, records)
            self._expires = time.monotonic() + RECORDS_TTL

        return self._records

    def query(self, filters: list | None = None, options: dict | None = None):
        rv = []
        if self.middleware.call_sync('ipmi.is_loaded'):
            with connect_bmc() as fd:
                records, thresholds = self.records(fd)
                readings = sensors.read_sensors(fd, records)

            for i in readings:
                limits = thresholds.get(i.record_id)
                rv.append({
                    'id': str(i.record_id),
                    'name': i.name,
                    'type': i.sensor_type_name,
                    'state': 'N/A' if i.state is None else i.state.name.capitalize(),
                    'reading': format_number(i.value),
                    'units': i.unit or 'N/A',
                    **{
                        k.name.replace('_', '-'): format_number(getattr(limits, k.name, None))
                        for k in fields(sensors.Thresholds)
                    },
                    'event': ['n/a'] if i.status is None else [e.lower() for e in i.events] or ['ok'],
                })

        return filter_list(rv, filters or [], options or {})
