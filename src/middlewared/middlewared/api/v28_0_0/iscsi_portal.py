import ipaddress
from typing import Annotated, Literal

from middlewared.api.base import (
    Field,
    Multiline,
    NonEmptyString,
    model,
)

__all__ = [
    "ISCSIPortalEntry",
    "ISCSIPortalListenIpChoicesArgs",
    "ISCSIPortalListenIpChoicesResult",
    "ISCSIPortalCreateArgs",
    "ISCSIPortalCreateResult",
    "ISCSIPortalUpdateArgs",
    "ISCSIPortalUpdateResult",
    "ISCSIPortalDeleteArgs",
    "ISCSIPortalDeleteResult",
]


def validate_ip(value: str) -> str:
    ipaddress.ip_address(value)
    return value


@model
class IscsiPortalIP:
    ip: Annotated[NonEmptyString, validate_ip] = Field(description="IP address for the iSCSI portal to listen on.")


@model
class IscsiPortalIPInfo(IscsiPortalIP):
    port: int = Field(description="TCP port number for the iSCSI portal.")


@model
class ISCSIPortalEntry:
    id: int = Field(description="Unique identifier for the iSCSI portal.")
    listen: list[IscsiPortalIPInfo] = Field(
        description="Array of IP address and port combinations for the portal to listen on.",
    )
    tag: int = Field(description="Numeric tag used to associate this portal with iSCSI targets.")
    comment: Multiline[str] = Field(default="", description="Optional comment describing the portal.")


@model
class ISCSIPortalListenIpChoicesArgs:
    pass


@model
class ISCSIPortalListenIpChoicesResult:
    result: dict[str, str] = Field(
        description=(
            "Object mapping IP addresses to their underlying constituents. Only static IP addresses will be included. "
            "On ALUA-enabled high availability systems, VIPs will be mapped to the pair of corresponding underlying "
            "addresses, one per node."
        ),
    )


@model(omit=("id", "tag"))
class IscsiPortalCreate(ISCSIPortalEntry):
    listen: list[IscsiPortalIP] = Field(description="Array of IP addresses for the portal to listen on.")


@model
class ISCSIPortalCreateArgs:
    iscsi_portal_create: IscsiPortalCreate = Field(description="iSCSI portal configuration data for creation.")


@model
class ISCSIPortalCreateResult:
    result: ISCSIPortalEntry = Field(description="The created iSCSI portal configuration.")


@model(update=True)
class IscsiPortalUpdate(IscsiPortalCreate):
    pass


@model
class ISCSIPortalUpdateArgs:
    id: int = Field(description="ID of the iSCSI portal to update.")
    iscsi_portal_update: IscsiPortalUpdate = Field(description="Updated iSCSI portal configuration data.")


@model
class ISCSIPortalUpdateResult:
    result: ISCSIPortalEntry = Field(description="The updated iSCSI portal configuration.")


@model
class ISCSIPortalDeleteArgs:
    id: int = Field(description="ID of the iSCSI portal to delete.")


@model
class ISCSIPortalDeleteResult:
    result: Literal[True] = Field(description="Returns `true` when the iSCSI portal is successfully deleted.")
