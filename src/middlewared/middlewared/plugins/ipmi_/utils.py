from collections.abc import Iterator
from contextlib import contextmanager

from truenas_pyipmi.errors import IpmiError
from truenas_pyipmi.transport import open_bmc

from middlewared.service_exception import CallError

__all__ = ("connect_bmc",)


@contextmanager
def connect_bmc() -> Iterator[int]:
    """Open the local BMC and raise `CallError` for any problem with it."""
    try:
        with open_bmc() as fd:
            yield fd
    except (IpmiError, OSError) as e:
        raise CallError(f"Failed to communicate with the BMC: {e}") from e
