import threading

from truenas_pyipmi import sel
from truenas_pyipmi.timestamps import decode_timestamp

from middlewared.api import api_method
from middlewared.api.current import (
    IpmiSelClearArgs,
    IpmiSelClearResult,
    IpmiSelElistEntry,
    IpmiSelInfoArgs,
    IpmiSelInfoResult,
)
from middlewared.service import Service, filterable_api_method, job, private
from middlewared.utils.filter_list import filter_list

from .utils import connect_bmc

SEL_LOCK = 'sel_lock'


def format_event(event: sel.SelEvent) -> dict[str, str]:
    direction = 'N/A'
    if event.asserted is not None:
        direction = 'Assertion Event' if event.asserted else 'Deassertion Event'

    return {
        'id': str(event.record_id),
        # The webUI parses these two formats
        'date': event.time.strftime('%b-%d-%Y') if event.time else 'N/A',
        'time': event.time.strftime('%H:%M:%S') if event.time else 'N/A',
        'name': event.sensor_name or 'N/A',
        'type': event.sensor_type_name or 'N/A',
        'event_direction': direction,
        'event': ' ; '.join((event.text, *event.details)),
    }


def format_timestamp(timestamp: int) -> str:
    if (time := decode_timestamp(timestamp)) is None:
        return f'Post-Init {timestamp} s'
    return time.strftime('%m/%d/%Y - %H:%M:%S')


def format_info(info: sel.SelInfo, allocation: sel.SelAllocation | None) -> dict[str, str]:
    def supported(value: bool) -> str:
        return 'supported' if value else 'unsupported'

    rv = {
        'sel_version': info.version,
        'number_of_log_entries': str(info.entries),
        'free_space_remaining': f'{info.free_bytes} bytes',
        'recent_erase_timestamp': format_timestamp(info.last_erase),
        'get_sel_allocation_information_command': supported(info.allocation_supported),
        'reserve_sel_command': supported(info.reserve_supported),
        'partial_add_sel_entry_command': supported(info.partial_add_supported),
        'delete_sel_command': supported(info.delete_supported),
        'events_dropped_due_to_lack_of_space': 'Yes' if info.overflow else 'No',
    }
    if allocation is not None:
        rv |= {
            'number_of_possible_allocation_units': str(allocation.units),
            'allocation_unit_size': f'{allocation.unit_bytes} bytes',
            'number_of_free_allocation_units': str(allocation.free_units),
            'largest_free_block': f'{allocation.largest_free_block} allocation units',
            'maximum_record_size': f'{allocation.largest_record} allocation units',
        }

    return rv


class IpmiSelService(Service):

    class Config:
        namespace = 'ipmi.sel'
        cli_namespace = 'service.ipmi.sel'

    def __init__(self, middleware):
        super().__init__(middleware)
        self._lock = threading.Lock()
        self._records: tuple[sel.SelRecord, ...] = ()

    @private
    def events(self) -> list[sel.SelEvent]:
        """Return the events of the log.

        The BMC sends one record at a time, so reading a large log takes more than half a minute. Only the first call
        does that. The next calls read the records that are new.
        """
        if not self.middleware.call_sync('ipmi.is_loaded'):
            return []

        sensor_records, _ = self.middleware.call_sync('ipmi.sensors.records')
        with self._lock:
            with connect_bmc() as fd:
                self._records = sel.refresh_records(fd, self._records)
            records = self._records

        return [sel.decode_record(record, sensor_records) for record in records]

    @private
    def space(self) -> tuple[sel.SelInfo, sel.SelAllocation | None] | None:
        """Return the size of the log. A BMC does not have to report the allocation."""
        if not self.middleware.call_sync('ipmi.is_loaded'):
            return None

        with connect_bmc() as fd:
            info = sel.read_info(fd)
            return info, sel.read_allocation(fd) if info.allocation_supported else None

    # `elist` and `info` must not be transient, because an API client gets no events for a transient job and can not
    # follow it.
    @filterable_api_method(item=IpmiSelElistEntry, roles=['IPMI_READ'])
    @job()
    def elist(self, job, filters, options):
        """Query IPMI System Event Log (SEL) extended list."""
        job.set_progress(78, 'Enumerating extended event log info')
        rv = [format_event(event) for event in self.events()]
        job.set_progress(100, 'Parsing extended event log complete')
        return filter_list(rv, filters, options)

    @api_method(
        IpmiSelInfoArgs,
        IpmiSelInfoResult,
        roles=['IPMI_READ']
    )
    @job()
    def info(self, job):
        """Query General information about the IPMI System Event Log."""
        job.set_progress(78, 'Enumerating general extended event log info')
        space = self.space()
        job.set_progress(100, 'Parsing general extended event log complete')
        return {} if space is None else format_info(*space)

    @api_method(
        IpmiSelClearArgs,
        IpmiSelClearResult,
        roles=['IPMI_WRITE'],
    )
    @job(lock=SEL_LOCK, lock_queue_size=1)
    def clear(self, job):
        """
        Clear all entries from the IPMI System Event Log (SEL).
        """
        if self.middleware.call_sync('ipmi.is_loaded'):
            with self._lock, connect_bmc() as fd:
                self._records = ()
                sel.clear_log(fd)
