# Copyright (c) - iXsystems Inc. dba TrueNAS
#
# Licensed under the terms of the TrueNAS Enterprise License Agreement
# See the file LICENSE.IX for complete terms and conditions

from truenas_pyipmi.constants import CC_INSUFFICIENT_PRIVILEGE
from truenas_pyipmi.errors import CompletionError
from truenas_pyipmi.transport import send_command

from middlewared.plugins.ipmi_.utils import connect_bmc

NETFN_OEM = 0x3c
IDENTIFY_LED = 0x22  # blue
FAULT_LED = 0x39  # yellow


class InsufficientPrivilege(Exception):
    pass


def get_commands(status):
    """Return the LEDs to change and the state of each one"""
    if status in ('OFF', 'CLEAR'):
        return ((IDENTIFY_LED, 0), (FAULT_LED, 0))
    elif status in ('ON', 'IDENT', 'IDENTIFY'):
        return ((IDENTIFY_LED, 1),)
    elif status == 'FAULT':
        return ((FAULT_LED, 1),)
    else:
        raise ValueError(f'Invalid status: {status!r}')


def set_slot_status(slot, status):
    """Will send a command `status` to toggle the LED drive bay for a given `slot`"""
    if slot < 1 or slot > 24:
        raise ValueError(f'Invalid slot: {slot!r}')

    with connect_bmc() as fd:
        for command, state in get_commands(status):
            try:
                send_command(fd, NETFN_OEM, command, bytes((1, slot, state)))
            except CompletionError as e:
                if e.code == CC_INSUFFICIENT_PRIVILEGE:
                    raise InsufficientPrivilege()
                raise
