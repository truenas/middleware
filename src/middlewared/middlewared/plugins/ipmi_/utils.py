from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from truenas_pyipmi import sel
from truenas_pyipmi.errors import IpmiError
from truenas_pyipmi.sensors import SensorReading
from truenas_pyipmi.transport import open_bmc, send_command

from middlewared.service_exception import CallError

__all__ = ("BMCStatus", "connect_bmc", "overwrites_log", "read_space")

SUPERMICRO = 10876


@dataclass(frozen=True, slots=True, kw_only=True)
class BMCStatus:
    """Everything that the alerts need from the BMC."""

    firmware_version: str
    events: list[sel.SelEvent]
    # `None` if the log can not run out of space or the BMC does not report it
    allocation: sel.SelAllocation | None
    readings: tuple[SensorReading, ...]


@contextmanager
def connect_bmc() -> Iterator[int]:
    """Open the local BMC and raise `CallError` for any problem with it."""
    try:
        with open_bmc() as fd:
            yield fd
    except (IpmiError, OSError) as e:
        raise CallError(f"Failed to communicate with the BMC: {e}") from e


def read_space(fd: int) -> tuple[sel.SelInfo, sel.SelAllocation | None]:
    """Return the size of the log. A BMC does not have to report the allocation."""
    info = sel.read_info(fd)
    return info, sel.read_allocation(fd) if info.allocation_supported else None


def overwrites_log(fd: int, manufacturer_id: int, info: sel.SelInfo) -> bool:
    """Tell if the BMC overwrites the oldest events when the log is full. This is a setting of the BMC (NAS-126972)."""
    if manufacturer_id == SUPERMICRO:
        # There is no command for the setting. The log stopped if it is full and still has its first record.
        return info.free_bytes > 0 or next(sel.read_records(fd)).record_id != 1

    try:
        # A command of AMI, which made the BMC firmware of most other boards
        return send_command(fd, 0x32, 0x7E, timeout=2.0) == b"\x01"
    except IpmiError:
        return False
