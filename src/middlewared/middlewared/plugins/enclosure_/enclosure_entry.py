# Copyright (c) - iXsystems Inc. dba TrueNAS
#
# Licensed under the terms of the TrueNAS Enterprise License Agreement
# See the file LICENSE.IX for complete terms and conditions

"""Turn the result of `truenas_pyenclosure` into the dictionaries that `enclosure2.query` returns.

API users depend on each key and value here, so a change to this file is a change to the API.
"""

from typing import Any

from truenas_pyenclosure.bays import SLOT_KIND, Bay
from truenas_pyenclosure.constants import ElementType
from truenas_pyenclosure.platforms import Side
from truenas_pyenclosure.resolve import Enclosure
from truenas_pyenclosure.ses import element_reading, reading_text, status_text

__all__ = ("make_entry",)


def make_row(name: str | None, status: str, value: str | None, value_raw: int | None) -> dict[str, Any]:
    return {
        "descriptor": "<empty>" if name is None else name,
        "status": status,
        "value": value,
        "value_raw": value_raw,
    }


def make_bay_row(bay: Bay, model: str, pci_bays: list[int]) -> dict[str, Any]:
    """Return the row of one drive bay.

    `original` says where the bay is on its own SES device. A bay without an SES device counts from 1 among `pci_bays`,
    which are all such bays of the enclosure, and has an enclosure id that is made from the model.
    """
    if bay.ses_slot is None:
        slot: int | None = pci_bays.index(bay.number) + 1
        descriptor: str | None = f"Disk #{slot}"
        original = {"enclosure_id": f"{model.lower()}_nvme_enclosure", "enclosure_sg": None, "enclosure_bsg": None}
    else:
        device = bay.ses_slot.device
        slot = bay.ses_slot.element.slot
        descriptor = bay.ses_slot.status_element.descriptor
        original = {
            "enclosure_id": device.ses.identifier,
            "enclosure_sg": f"/dev/{device.sg}",
            "enclosure_bsg": f"/dev/bsg/{device.address}",
        }
    value = reading_text(element_reading(ElementType.ARRAY_DEVICE_SLOT, bay.status))
    return make_row(descriptor, status_text(bay.status), value, bay.status) | {
        "dev": bay.drive,
        "supports_identify_light": bay.can_identify,
        "drive_bay_light_status": None if bay.light_is_on is None else "ON" if bay.light_is_on else "OFF",
        "is_front": bay.side is Side.FRONT,
        "is_rear": bay.side is Side.REAR,
        "is_top": bay.side is Side.TOP,
        "is_internal": bay.side is Side.INTERNAL,
        "original": original | {"descriptor": f"slot{slot}", "slot": slot},
    }


def make_elements(enclosure: Enclosure) -> dict[str, dict[int, dict[str, Any]]]:
    """Return the bays and the sensors by their type and their number."""
    elements: dict[str, dict[int, dict[str, Any]]] = {}
    if enclosure.bays:
        pci_bays = [bay.number for bay in enclosure.bays if bay.ses_slot is None]
        elements[SLOT_KIND] = {bay.number: make_bay_row(bay, enclosure.model, pci_bays) for bay in enclosure.bays}
    for sensor in enclosure.sensors:
        elements.setdefault(sensor.kind, {})[int(sensor.key)] = make_row(
            sensor.name, sensor.status_text, sensor.reading_text, sensor.status
        )
    return elements


def make_entry(enclosure: Enclosure, product_name: str) -> dict[str, Any]:
    """Return `enclosure` without the label of the user. `product_name` is the one in DMI."""
    device, counts = enclosure.device, enclosure.bay_counts
    entry: dict[str, Any] = {
        "name": enclosure.name,
        "model": enclosure.model,
        "controller": enclosure.is_controller,
        # An enclosure without an SES device has always had its own id here.
        "dmi": enclosure.identifier if device is None else product_name,
        "status": list(enclosure.conditions),
        "id": enclosure.identifier,
    }
    if device is None:
        entry |= {"bsg": None, "sg": None}
    else:
        entry |= {
            "vendor": device.vendor,
            "product": device.product,
            "revision": device.revision,
            "bsg": f"/dev/bsg/{device.address}",
            "sg": f"/dev/{device.sg}",
            "pci": device.address,
            "top_slots": counts[Side.TOP],
        }
    if enclosure.rackmount is not None:
        entry |= {
            "rackmount": enclosure.rackmount,
            "top_loaded": counts[Side.TOP] > 0,
            "front_loaded": counts[Side.FRONT] > 0,
            "front_slots": counts[Side.FRONT],
            "rear_slots": counts[Side.REAR],
            "internal_slots": counts[Side.INTERNAL],
        }
    return entry | {"elements": make_elements(enclosure)}
