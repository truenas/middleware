from typing import Annotated

from middlewared.api.base import (
    Field,
    Limits,
    TimeString,
    model,
)

__all__ = ["PoolResilverEntry", "PoolResilverUpdate", "PoolResilverUpdateArgs", "PoolResilverUpdateResult"]


@model
class PoolResilverEntry:
    id: int = Field(description="Unique identifier for the resilver schedule entry.")
    begin: TimeString = Field(
        default="18:00",
        description="Time when the resilver operations window begins (24-hour format).",
    )
    end: TimeString = Field(
        default="9:00",
        description="Time when the resilver operations window ends (24-hour format).",
    )
    enabled: bool = Field(default=True, description="Whether the resilver schedule is enabled.")
    weekday: list[Annotated[int, Limits(ge=1, le=7)]] = Field(
        default=list(range(1, 8)),
        description="Array of weekdays when resilver operations are allowed (1=Monday through 7=Sunday).",
    )


@model(update=True, omit=("id",))
class PoolResilverUpdate(PoolResilverEntry):
    pass


@model
class PoolResilverUpdateArgs:
    data: PoolResilverUpdate = Field(description="The resilver schedule configuration to update.")


@model
class PoolResilverUpdateResult:
    result: PoolResilverEntry = Field(description="The updated resilver schedule configuration.")
