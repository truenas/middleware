from __future__ import annotations

from enum import Enum
from typing import Any


class InterfaceType(Enum):
    BRIDGE = "BRIDGE"
    LINK_AGGREGATION = "LINK_AGGREGATION"
    PHYSICAL = "PHYSICAL"
    UNKNOWN = "UNKNOWN"
    VLAN = "VLAN"


def interface_type(iface_state: dict[str, Any]) -> InterfaceType:
    if iface_state["name"].startswith("br"):
        return InterfaceType.BRIDGE
    elif iface_state["name"].startswith("bond"):
        return InterfaceType.LINK_AGGREGATION
    elif iface_state["name"].startswith("vlan"):
        return InterfaceType.VLAN
    elif not iface_state["cloned"]:
        return InterfaceType.PHYSICAL
    else:
        return InterfaceType.UNKNOWN


def validate_name(type_: InterfaceType, name: str) -> None:
    if type_ == InterfaceType.BRIDGE:
        if not (name.startswith("br") and name[2:].isdigit()):
            raise ValueError('Bridge interface must start with "br" followed by an unique number.')

    if type_ == InterfaceType.LINK_AGGREGATION:
        if not (name.startswith("bond") and name[4:].isdigit()):
            raise ValueError('Link aggregation interface must start with "bond" followed by an unique number.')

    if type_ == InterfaceType.VLAN:
        if not (name.startswith("vlan") and name[4:].isdigit()):
            raise ValueError('VLAN interface must start with "vlan" followed by an unique number.')
