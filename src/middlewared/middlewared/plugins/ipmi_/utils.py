from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from truenas_pyipmi import sel
from truenas_pyipmi.errors import IpmiError
from truenas_pyipmi.sensors import SensorReading
from truenas_pyipmi.transport import open_bmc

from middlewared.service_exception import CallError

__all__ = ("BMCStatus", "connect_bmc", "read_space")


@dataclass(frozen=True, slots=True, kw_only=True)
class BMCStatus:
    """Everything that the alerts need from the BMC."""

    firmware_version: str
    events: list[sel.SelEvent]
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
