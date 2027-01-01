from typing import Literal

from middlewared.api.base import Field, model, single_argument_args

__all__ = ["Enclosure2Entry", "Enclosure2SetSlotStatusArgs", "Enclosure2SetSlotStatusResult"]


@model(unknown="keep")
class Enclosure2Entry:
    pass


@single_argument_args("enclosure2_set_slot_status")
@model
class Enclosure2SetSlotStatusArgs:
    enclosure_id: str = Field(description="Logical identifier of the enclosure.")
    slot: int = Field(description="Number of the drive bay whose status should change.")
    status: Literal["CLEAR", "ON", "OFF"] = Field(description="The status to set on the slot.")


@model
class Enclosure2SetSlotStatusResult:
    result: None
