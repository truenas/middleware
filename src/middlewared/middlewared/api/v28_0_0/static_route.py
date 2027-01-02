from middlewared.api.base import (
    Field,
    Multiline,
    NonEmptyString,
    model,
)

__all__ = [
    "StaticRouteEntry",
    "StaticRouteCreate",
    "StaticRouteUpdate",
    "StaticRouteUpdateArgs",
    "StaticRouteUpdateResult",
    "StaticRouteCreateArgs",
    "StaticRouteCreateResult",
    "StaticRouteDeleteArgs",
    "StaticRouteDeleteResult",
]


@model
class StaticRouteEntry:
    destination: NonEmptyString = Field(description="Destination network or host for this static route.")
    gateway: NonEmptyString = Field(description="Gateway IP address for this static route.")
    description: Multiline[str] = Field(default="", description="Optional description for this static route.")
    id: int = Field(description="Unique identifier for this static route.")


@model(omit=("id",))
class StaticRouteCreate(StaticRouteEntry):
    pass


@model
class StaticRouteCreateArgs:
    data: StaticRouteCreate = Field(description="Configuration for the new static route.")


@model
class StaticRouteCreateResult:
    result: StaticRouteEntry = Field(description="The newly created static route configuration.")


@model(update=True)
class StaticRouteUpdate(StaticRouteCreate):
    pass


@model
class StaticRouteUpdateArgs:
    id: int = Field(description="ID of the static route to update.")
    data: StaticRouteUpdate = Field(description="Updated configuration for the static route.")


@model
class StaticRouteUpdateResult:
    result: StaticRouteEntry = Field(description="The updated static route configuration.")


@model
class StaticRouteDeleteArgs:
    id: int = Field(description="ID of the static route to delete.")


@model
class StaticRouteDeleteResult:
    result: bool = Field(description="Whether the static route was successfully deleted.")
