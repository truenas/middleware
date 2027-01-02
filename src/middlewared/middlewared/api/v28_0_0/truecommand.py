import enum
from typing import Annotated, Literal

from middlewared.api.base import Field, Limits, Secret, model

__all__ = [
    "TRUECOMMAND_CONNECTING_STATUS_REASON",
    "TRUECOMMAND_DISABLED_ON_STANDBY_STATUS_REASON",
    "TruecommandStatus",
    "TruecommandStatusReason",
    "TruecommandEntry",
    "TruecommandUpdate",
    "TruecommandUpdateArgs",
    "TruecommandUpdateResult",
    "TruecommandConfigChangedEvent",
]

TRUECOMMAND_CONNECTING_STATUS_REASON = "Waiting for connection from Truecommand."
TRUECOMMAND_DISABLED_ON_STANDBY_STATUS_REASON = "Truecommand service is disabled on standby controller"


class TruecommandStatus(enum.Enum):
    CONNECTED = "CONNECTED"
    CONNECTING = "CONNECTING"
    DISABLED = "DISABLED"
    FAILED = "FAILED"


# In the database we save 3 states, CONNECTED/DISABLED/FAILED
# Connected is saved when portal has approved an api key
# Disabled is saved when TC service is disabled
# Failed is saved when portal revokes an api key
#
# We report CONNECTED to the user when we have an active wireguard
# connection with TC which is not failing a health check.
# If portal has not approved the api key yet but has registered it
# we report CONNECTING to the user.
# Connecting is also reported when wireguard connection fails health
# check


class TruecommandStatusReason(enum.Enum):
    CONNECTED = "Truecommand service is connected."
    CONNECTING = "Pending Confirmation From iX Portal for Truecommand API Key."
    DISABLED = "Truecommand service is disabled."
    FAILED = "Truecommand API Key Disabled by iX Portal."


@model
class TruecommandEntry:
    id: int = Field(description="Unique identifier for the TrueCommand configuration.")
    api_key: Secret[str | None] = Field(
        description="API key for authenticating with TrueCommand services. `null` if not configured.",
    )
    status: Literal[tuple(s.value for s in TruecommandStatus)] = Field(
        description="Current connection status with TrueCommand service.",
    )
    status_reason: Literal[
        tuple(s.value for s in TruecommandStatusReason)
        + tuple([TRUECOMMAND_CONNECTING_STATUS_REASON, TRUECOMMAND_DISABLED_ON_STANDBY_STATUS_REASON])
    ] = Field(description="Explanation of the current TrueCommand connection status.")
    remote_url: str | None = Field(description="URL of the connected TrueCommand instance. `null` if not connected.")
    remote_ip_address: str | None = Field(
        description="IP address of the connected TrueCommand instance. `null` if not connected.",
    )
    enabled: bool = Field(description="Whether TrueCommand integration is enabled.")


@model(update=True)
class TruecommandUpdate:
    enabled: bool = Field(description="Whether to enable TrueCommand integration.")
    api_key: Secret[Annotated[str, Limits(min_length=16, max_length=16)] | None] = Field(
        description=(
            "16-character API key for TrueCommand authentication, obtained from iX Portal. "
            "`null` to disable integration."
        ),
    )


@model
class TruecommandUpdateArgs:
    truecommand_update: TruecommandUpdate = Field(description="TrueCommand configuration changes to apply.")


@model
class TruecommandUpdateResult:
    result: TruecommandEntry = Field(
        description="The updated TrueCommand configuration with current connection status.",
    )


@model
class TruecommandConfigChangedEvent:
    fields: "TruecommandConfigChangedEventFields" = Field(description="Event fields.")


@model(omit=("api_key",))
class TruecommandConfigChangedEventFields(TruecommandEntry):
    pass
