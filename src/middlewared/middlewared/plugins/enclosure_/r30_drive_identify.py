# Copyright (c) - iXsystems Inc. dba TrueNAS
#
# Licensed under the terms of the TrueNAS Enterprise License Agreement
# See the file LICENSE.IX for complete terms and conditions

from middlewared.plugins.ipmi_.utils import connect_bmc

from .bmc_i2c import read_register, write_and_verify_register, write_register

I2C_BUS = 0x07
# The LED controllers are behind channel 4 of this switch
I2C_SWITCH = 0xe6
NVME_CONTROLLERS = (0xc0, 0xc2, 0xc4)
# A bit is 1 when the BMC controls the LED of the bay and 0 when the drive controls it
MANUAL_REGISTER = 0x3c
# A bit is 1 when the red and green LEDs of the bay blink fast
LOCATE_REGISTER = 0x42


def slot_to_controller_and_bay_mapping(slot):
    mapping = {
        # bays 1-8
        1: (NVME_CONTROLLERS[0], 0x01),
        2: (NVME_CONTROLLERS[0], 0x04),
        3: (NVME_CONTROLLERS[0], 0x10),
        4: (NVME_CONTROLLERS[0], 0x40),
        5: (NVME_CONTROLLERS[1], 0x01),
        6: (NVME_CONTROLLERS[1], 0x04),
        7: (NVME_CONTROLLERS[0], 0x02),
        8: (NVME_CONTROLLERS[0], 0x08),
        # bays 9-12
        9: (NVME_CONTROLLERS[0], 0x20),
        10: (NVME_CONTROLLERS[0], 0x80),
        11: (NVME_CONTROLLERS[1], 0x02),
        12: (NVME_CONTROLLERS[1], 0x08),
        # bays 13-16
        13: (NVME_CONTROLLERS[2], 0x04),
        14: (NVME_CONTROLLERS[2], 0x01),
        15: (NVME_CONTROLLERS[2], 0x08),
        16: (NVME_CONTROLLERS[2], 0x02),
    }
    try:
        return mapping[slot]
    except KeyError:
        raise ValueError(f'{slot!r} is invalid')


def led_status_mapping(status):
    mapping = {
        'OFF': False,
        'CLEAR': False,
        'IDENTIFY': True,
        'ON': True,
    }
    try:
        return mapping[status]
    except KeyError:
        raise ValueError(f'{status!r} is invalid')


def set_slot_status(slot, status):
    """
    Turn the identify LED of one bay on or off.

    The vendor stops the sensor scan of the BMC (`0x30 0x02 0x00`) before this, see NAS-131568. Do NOT do that, because
    there is no known command to start it again and all sensors keep their last value until the BMC restarts.
    """
    ctrl, bay = slot_to_controller_and_bay_mapping(slot)
    enable = led_status_mapping(status)

    with connect_bmc() as fd:
        write_register(fd, I2C_BUS, I2C_SWITCH, 4, 4)
        locate = read_register(fd, I2C_BUS, ctrl, LOCATE_REGISTER)
        locate = locate | bay if enable else locate & ~bay
        # The BMC only has to control the bays that blink, so both registers get the same bits
        registers = (MANUAL_REGISTER, LOCATE_REGISTER) if enable else (LOCATE_REGISTER, MANUAL_REGISTER)
        for register in registers:
            write_and_verify_register(fd, I2C_BUS, ctrl, register, locate)
