# Copyright (c) - iXsystems Inc. dba TrueNAS
#
# Licensed under the terms of the TrueNAS Enterprise License Agreement
# See the file LICENSE.IX for complete terms and conditions

import time

from truenas_pyipmi.errors import CompletionError
from truenas_pyipmi.transport import send_command

from middlewared.service_exception import CallError

__all__ = ("read_register", "write_register", "write_and_verify_register")

NETFN_APP = 0x06
MASTER_WRITE_READ = 0x52

ATTEMPTS = 5
VERIFY_TIMEOUT = 0.2


def read_register(fd: int, bus: int, address: int, register: int) -> int:
    """Read a register of a device that is on an I2C bus of the BMC."""
    if not (reply := send_command(fd, NETFN_APP, MASTER_WRITE_READ, bytes((bus, address, 1, register)))):
        raise CallError(f"I2C device {address:#04x} sent no value for register {register:#04x}")
    return reply[0]


def write_register(fd: int, bus: int, address: int, register: int, value: int) -> None:
    send_command(fd, NETFN_APP, MASTER_WRITE_READ, bytes((bus, address, 0, register, value)))


def write_and_verify_register(fd: int, bus: int, address: int, register: int, value: int) -> None:
    """Write a register until the device gives the new value back.

    The R30 needs up to 16 milliseconds for this, and until then it gives the old value.
    """
    for _ in range(ATTEMPTS):
        try:
            write_register(fd, bus, address, register, value)
            deadline = time.monotonic() + VERIFY_TIMEOUT
            while time.monotonic() < deadline:
                if read_register(fd, bus, address, register) == value:
                    return
        except CompletionError:
            continue

    raise CallError(f"Failed to write {value:#04x} to register {register:#04x} of I2C device {address:#04x}")
