# Copyright (c) - iXsystems Inc. dba TrueNAS
#
# Licensed under the terms of the TrueNAS Enterprise License Agreement
# See the file LICENSE.IX for complete terms and conditions

from .constants import (
    DISK_FRONT_KEY,
    DISK_INTERNAL_KEY,
    DISK_REAR_KEY,
    DISK_TOP_KEY,
    MAPPED_SLOT_KEY,
    SUPPORTS_IDENTIFY_KEY,
    SYSFS_SLOT_KEY,
)
from .enums import JbofModels

# If SUPPORTS_IDENTIFY_STATUS_KEY is absent from a slot mapping then
# its value will be the same as SUPPORTS_IDENTIFY_KEY for that slot.
# (Usually, if IDENT is enabled, then its status can also be read.)


def get_jbof_slot_info(model):
    """This function returns a dictionary that maps
    nvme drives that are mounted via NVMe over Fabrics"""
    if model == JbofModels.ES24N.name:
        return {
            'any_version': True,
            'versions': {
                'DEFAULT': {
                    'model': {
                        model: {
                            i: {
                                SYSFS_SLOT_KEY: i,
                                MAPPED_SLOT_KEY: i,
                                SUPPORTS_IDENTIFY_KEY: True,
                                DISK_FRONT_KEY: True,
                                DISK_TOP_KEY: False,
                                DISK_REAR_KEY: False,
                                DISK_INTERNAL_KEY: False
                            } for i in range(1, 25)
                        },
                    }
                }
            }
        }
