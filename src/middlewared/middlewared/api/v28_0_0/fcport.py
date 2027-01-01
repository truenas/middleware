from typing import Literal

from middlewared.api.base import (
    WWPN,
    FibreChannelPortAlias,
    Field,
    model,
)

from .common import QueryArgs, QueryOptions

__all__ = [
    "FCPortEntry",
    "FCPortCreateArgs",
    "FCPortCreateResult",
    "FCPortUpdateArgs",
    "FCPortUpdateResult",
    "FCPortDeleteArgs",
    "FCPortDeleteResult",
    "FCPortPortChoicesArgs",
    "FCPortPortChoicesResult",
    "FCPortStatusArgs",
    "FCPortStatusResult",
]


@model
class FCPortEntry:
    id: int = Field(description="Unique identifier for the Fibre Channel port configuration.")
    port: FibreChannelPortAlias = Field(
        description="Alias name for the Fibre Channel port, or `alias/number` for an NPIV port.",
    )
    wwpn: WWPN | None = Field(description="World Wide Port Name for port A or `null` if not configured.")
    wwpn_b: WWPN | None = Field(description="World Wide Port Name for port B or `null` if not configured.")
    target: dict | None = Field(description="Target configuration object or `null` if not configured.")


@model(omit=("id", "wwpn", "wwpn_b", "target"))
class FCPortCreate(FCPortEntry):
    target_id: int = Field(description="ID of the target to associate with this FC port.")


@model
class FCPortCreateArgs:
    fc_Port_create: FCPortCreate = Field(description="Fibre Channel port configuration data for the new port.")


@model
class FCPortCreateResult:
    result: FCPortEntry = Field(description="The created Fibre Channel port configuration.")


@model(update=True)
class FCPortUpdate(FCPortCreate):
    pass


@model
class FCPortUpdateArgs:
    id: int = Field(description="ID of the Fibre Channel port to update.")
    fc_Port_update: FCPortUpdate = Field(description="Updated Fibre Channel port configuration data.")


@model
class FCPortUpdateResult:
    result: FCPortEntry = Field(description="The updated Fibre Channel port configuration.")


@model
class FCPortDeleteArgs:
    id: int = Field(description="ID of the Fibre Channel port to delete.")


@model
class FCPortDeleteResult:
    result: Literal[True] = Field(description="Returns `true` when the Fibre Channel port is successfully deleted.")


@model
class FCPortChoiceEntry:
    wwpn: WWPN | None = Field(description="World Wide Port Name for port A or `null` if not available.")
    wwpn_b: WWPN | None = Field(description="World Wide Port Name for port B or `null` if not available.")


@model
class FCPortPortChoicesArgs:
    include_used: bool = Field(default=True, description="Whether to include FC ports that are already in use.")


@model
class FCPortPortChoicesResult:
    result: dict[FibreChannelPortAlias, FCPortChoiceEntry] = Field(
        examples=[
            {
                "fc0": {"wwpn": "naa.2100001122334455", "wwpn_b": "naa.210000AABBCCDDEEFF"},
                "fc0/1": {"wwpn": "naa.2200001122334455", "wwpn_b": "naa.220000AABBCCDDEEFF"},
            },
        ]
    )


@model
class FCPortStatusOptionsExtra:
    with_lun_access: bool = Field(
        default=True,
        description=(
            "When `true`, only include Fibre Channel sessions that have access to at least one LUN (Logical Unit "
            "Number). When `false`, include all Fibre Channel sessions regardless of LUN access."
        ),
    )


@model
class FCPortStatusOptions(QueryOptions):
    extra: FCPortStatusOptionsExtra = FCPortStatusOptionsExtra()


@model
class FCPortStatusArgs(QueryArgs):
    options: FCPortStatusOptions = FCPortStatusOptions()


@model
class FCPortStatusResult:
    result: list = Field(description="Array of Fibre Channel port status information.")
