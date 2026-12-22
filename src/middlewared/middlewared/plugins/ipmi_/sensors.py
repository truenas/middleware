from collections.abc import Mapping
import threading
import time

from truenas_pyipmi import sdr, sensors

from middlewared.service import Service
from middlewared.utils.filter_list import filter_list

from .utils import connect_bmc

RECORDS_TTL = 60 * 60

THRESHOLDS = (
    'lower_non_recoverable',
    'lower_critical',
    'lower_non_critical',
    'upper_non_critical',
    'upper_critical',
    'upper_non_recoverable',
)


def format_number(value: float | None) -> str:
    return 'N/A' if value is None else f'{value:.2f}'


class IpmiSensorsService(Service):

    class Config:
        namespace = 'ipmi.sensors'
        private = True
        cli_namespace = 'service.ipmi.sensors'

    def __init__(self, middleware):
        super().__init__(middleware)
        self._lock = threading.Lock()
        self._expires = 0.0
        self._records: tuple[sdr.SensorRecord, ...] = ()
        self._thresholds: Mapping[int, sensors.Thresholds] = {}

    def records(self) -> tuple[tuple[sdr.SensorRecord, ...], Mapping[int, sensors.Thresholds]]:
        """Return what the BMC knows about its sensors and the thresholds of each one by record ID.

        Reading this takes up to 4 seconds, and it only changes when someone changes a threshold or updates the BMC.
        """
        with self._lock:
            if time.monotonic() >= self._expires:
                with connect_bmc() as fd:
                    self._records = sdr.read_records(fd)
                    self._thresholds = sensors.read_thresholds(fd, self._records)
                self._expires = time.monotonic() + RECORDS_TTL

            return self._records, self._thresholds

    def readings(self) -> tuple[sensors.SensorReading, ...]:
        """Read all sensors of the BMC."""
        if not self.middleware.call_sync('ipmi.is_loaded'):
            return ()

        records, _ = self.records()
        with connect_bmc() as fd:
            return sensors.read_sensors(fd, records)

    def query(self, filters: list | None = None, options: dict | None = None):
        rv = []
        if readings := self.readings():
            _, thresholds = self.records()
            for i in readings:
                limits = thresholds.get(i.record_id)
                rv.append({
                    'id': str(i.record_id),
                    'name': i.name,
                    'type': i.sensor_type_name,
                    'state': 'N/A' if i.state is None else i.state.name.capitalize(),
                    'reading': format_number(i.value),
                    'units': i.unit or 'N/A',
                    **{k.replace('_', '-'): format_number(getattr(limits, k, None)) for k in THRESHOLDS},
                    'event': ['n/a'] if i.status is None else [e.lower() for e in i.events] or ['ok'],
                })

        return filter_list(rv, filters or [], options or {})
