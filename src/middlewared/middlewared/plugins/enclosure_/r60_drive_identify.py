# Copyright (c) - iXsystems Inc. dba TrueNAS
#
# Licensed under the terms of the TrueNAS Enterprise License Agreement
# See the file LICENSE.IX for complete terms and conditions

from middlewared.plugins.ipmi_.utils import connect_bmc

from .bmc_i2c import read_register, write_and_verify_register, write_register

I2C_BUS = 0x11
LED_CONTROLLER = 0xF0


def slot_to_group_and_bitmask_mapping(slot: int) -> tuple[int, int]:
    """Get the group selector and drive bitmask associated with an HDD."""
    mapping = {
        # Group 0x60 (HDDs 0-3, Physical drives 1-4)
        1: (0x60, 0x03),
        7: (0x60, 0x0C),
        2: (0x60, 0x30),
        8: (0x60, 0xC0),
        # Group 0x61 (HDDs 4-7, Physical drives 5-8)
        3: (0x61, 0x03),
        9: (0x61, 0x0C),
        4: (0x61, 0x30),
        10: (0x61, 0xC0),
        # Group 0x62 (HDDs 8-11, Physical drives 9-12)
        5: (0x62, 0x03),
        11: (0x62, 0x0C),
        6: (0x62, 0x30),
        12: (0x62, 0xC0),
    }
    try:
        return mapping[slot]
    except KeyError:
        raise ValueError(f'{slot!r} is invalid. Valid slots are 1-12')


def led_status_mapping(status: str) -> bool:
    mapping = {
        'OFF': False,
        'CLEAR': False,
        'IDENTIFY': True,
        'ON': True,
    }
    try:
        return mapping[status]
    except KeyError:
        raise ValueError(f'{status!r} is invalid. Valid statuses: OFF, CLEAR, IDENTIFY, ON')


def set_slot_status(slot: int, status: str) -> None:
    """Control the LED identification for individual drive slots using the R60-specific IPMI commands."""
    group, bitmask = slot_to_group_and_bitmask_mapping(slot)
    enable = led_status_mapping(status)

    with connect_bmc() as fd:
        # Enable BMC LED function
        # Prerequisite for using BMC LED commands
        write_register(fd, I2C_BUS, 0x20, 0xD1, 0x01)
        # Flash the slot's LED green and yellow or turn it off. The other slots of the group keep their state.
        leds = read_register(fd, I2C_BUS, LED_CONTROLLER, group)
        leds = leds | bitmask if enable else leds & ~bitmask
        write_and_verify_register(fd, I2C_BUS, LED_CONTROLLER, group, leds)
