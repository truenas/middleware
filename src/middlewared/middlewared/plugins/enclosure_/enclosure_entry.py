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

__all__ = ("make_entry", "make_jbof_entry")

# The rows of an enclosure by their type, and then by their number or name
Elements = dict[str, dict[int | str, dict[str, Any]]]


def make_row(name: str | None, status: str, value: str | None, value_raw: int | None) -> dict[str, Any]:
    return {
        "descriptor": "<empty>" if name is None else name,
        "status": status,
        "value": value,
        "value_raw": value_raw,
    }


def make_bay_row(bay: Bay, pci_bays: list[int], pci_enclosure_id: str) -> dict[str, Any]:
    """Return the row of one drive bay.

    `original` says where the bay is on its own SES device. A bay without an SES device counts from 1 among `pci_bays`,
    which are all such bays of the enclosure, and has `pci_enclosure_id` as its enclosure id.
    """
    if bay.ses_slot is None:
        slot: int | None = pci_bays.index(bay.number) + 1
        descriptor: str | None = f"Disk #{slot}"
        original = {"enclosure_id": pci_enclosure_id, "enclosure_sg": None, "enclosure_bsg": None}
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


def make_bay_rows(enclosure: Enclosure, pci_enclosure_id: str) -> dict[int | str, dict[str, Any]]:
    pci_bays = [bay.number for bay in enclosure.bays if bay.ses_slot is None]
    return {bay.number: make_bay_row(bay, pci_bays, pci_enclosure_id) for bay in enclosure.bays}


def make_elements(enclosure: Enclosure) -> Elements:
    """Return the bays and the sensors by their type and their number."""
    elements: Elements = {}
    if enclosure.bays:
        elements[SLOT_KIND] = make_bay_rows(enclosure, f"{enclosure.model.lower()}_nvme_enclosure")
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


def make_jbof_entry(enclosure: Enclosure, reported_uuid: str) -> dict[str, Any]:
    """Return a JBOF without the label of the user. It has fewer keys than the other enclosures.

    The id is the stored UUID, and `reported_uuid` is the one that the JBOF reports. They are different after the
    configuration of the JBOF was reset, until `jbof.reapply_config` stores the new one.
    """
    counts = enclosure.bay_counts
    elements: Elements = {SLOT_KIND: make_bay_rows(enclosure, enclosure.identifier)}
    for sensor in enclosure.sensors:
        # The key is a name such as PSU1, and a sensor without a name has always had None here.
        elements.setdefault(sensor.kind, {})[sensor.key] = make_row(
            sensor.name, sensor.status_text, sensor.reading_text, sensor.status
        ) | {"descriptor": sensor.name}
    return {
        "name": enclosure.name,
        "model": enclosure.model,
        "controller": enclosure.is_controller,
        "dmi": reported_uuid,
        "status": list(enclosure.conditions),
        "id": enclosure.identifier,
        "bsg": None,
        "sg": None,
        "rackmount": enclosure.rackmount,
        "top_loaded": counts[Side.TOP] > 0,
        "front_slots": counts[Side.FRONT],
        "rear_slots": counts[Side.REAR],
        "internal_slots": counts[Side.INTERNAL],
        "elements": elements,
    }
