from typing import Annotated, Literal

from middlewared.api.base import (
    Field,
    Limits,
    NonEmptyString,
    model,
)

__all__ = [
    "NTPServerEntry",
    "NTPServerCreate",
    "NTPServerUpdate",
    "NTPServerCreateArgs",
    "NTPServerCreateResult",
    "NTPServerUpdateArgs",
    "NTPServerUpdateResult",
    "NTPServerDeleteArgs",
    "NTPServerDeleteResult",
]


@model
class NTPServerEntry:
    id: int = Field(description="Unique identifier for the NTP server configuration.")
    address: str = Field(description="Hostname or IP address of the NTP server.")
    burst: bool = Field(default=False, description="Send a burst of packets when the server is reachable.")
    iburst: bool = Field(default=True, description="Send a burst of packets when the server is unreachable.")
    prefer: bool = Field(default=False, description="Mark this server as preferred for time synchronization.")
    minpoll: int = Field(default=6, description="Minimum polling interval (log2 seconds).")
    maxpoll: int = Field(default=10, description="Maximum polling interval (log2 seconds).")
    nts: bool = Field(
        default=False,
        description=(
            "Use Network Time Security (NTS) to authenticate this server.\n\n"
            "The server must support NTS key establishment on TCP port 4460. This system must trust the TLS "
            "certificate of the server. The certificate must match `address`. If `address` is an IP address, the "
            "certificate must include that IP address. The system clock must be approximately correct for the "
            "certificate check.\n\n"
            "When at least one NTS server is configured, the system ignores servers without NTS. This includes "
            "servers from DHCP. If no NTS server is reachable, the system does not adjust the clock."
        ),
    )


@model(omit=("id",))
class NTPServerCreate(NTPServerEntry):
    address: Annotated[NonEmptyString, Limits(pattern=r"^\S+$")] = Field(
        description="Hostname or IP address of the NTP server."
    )
    force: bool = Field(
        default=False,
        description=(
            "Skip the connection checks before saving. Without this option, the server must be reachable. If `nts` "
            "is set, NTS key establishment with the server must also succeed."
        ),
    )


@model(update=True)
class NTPServerUpdate(NTPServerCreate):
    pass


@model
class NTPServerCreateArgs:
    ntp_server_create: NTPServerCreate = Field(description="Configuration for creating a new NTP server.")


@model
class NTPServerUpdateArgs:
    id: int = Field(description="ID of the NTP server to update.")
    ntp_server_update: NTPServerUpdate = Field(description="Updated configuration for the NTP server.")


@model
class NTPServerCreateResult:
    result: NTPServerEntry = Field(description="The newly created NTP server configuration.")


@model
class NTPServerUpdateResult:
    result: NTPServerEntry = Field(description="The updated NTP server configuration.")


@model
class NTPServerDeleteArgs:
    id: int = Field(description="ID of the NTP server to delete.")


@model
class NTPServerDeleteResult:
    result: Literal[True] = Field(description="Always returns true on successful NTP server deletion.")
