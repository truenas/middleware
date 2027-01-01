from typing import Literal

from middlewared.api.base import (
    WWPN,
    FibreChannelHostAlias,
    Field,
    model,
)

__all__ = [
    "FCHostEntry",
    "FCHostCreateArgs",
    "FCHostCreateResult",
    "FCHostUpdateArgs",
    "FCHostUpdateResult",
    "FCHostDeleteArgs",
    "FCHostDeleteResult",
]


@model
class FCHostEntry:
    id: int = Field(description="Unique identifier for the Fibre Channel host configuration.")
    alias: FibreChannelHostAlias = Field(description="Human-readable alias for the Fibre Channel host.")
    wwpn: WWPN | None = Field(
        default=None,
        description="World Wide Port Name (NAA format) for Controller A, or `null` if not configured.",
    )
    wwpn_b: WWPN | None = Field(
        default=None,
        description=(
            "World Wide Port Name (NAA format) for Controller B, or `null` if not configured. Only applicable to HA "
            "systems."
        ),
    )
    npiv: int = Field(default=0, description="Number of N_Port ID Virtualization (NPIV) virtual ports to create.")


@model(omit=("id",))
class FCHostCreate(FCHostEntry):
    pass


@model
class FCHostCreateArgs:
    fc_host_create: FCHostCreate = Field(description="Fibre Channel host configuration data for the new host.")


@model
class FCHostCreateResult:
    result: FCHostEntry = Field(description="The created Fibre Channel host configuration.")


@model(update=True)
class FCHostUpdate(FCHostCreate):
    pass


@model
class FCHostUpdateArgs:
    id: int = Field(description="ID of the Fibre Channel host to update.")
    fc_host_update: FCHostUpdate = Field(description="Updated Fibre Channel host configuration data.")


@model
class FCHostUpdateResult:
    result: FCHostEntry = Field(description="The updated Fibre Channel host configuration.")


@model
class FCHostDeleteArgs:
    id: int = Field(description="ID of the Fibre Channel host to delete.")


@model
class FCHostDeleteResult:
    result: Literal[True] = Field(description="Returns `true` when the Fibre Channel host is successfully deleted.")
