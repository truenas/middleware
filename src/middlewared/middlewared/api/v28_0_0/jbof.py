from typing import Literal

from middlewared.api.base import (
    Field,
    IPvAnyAddress,
    Multiline,
    NotRequired,
    Secret,
    model,
)

__all__ = [
    "JBOFEntry",
    "JBOFCreateArgs",
    "JBOFCreateResult",
    "JBOFDeleteArgs",
    "JBOFDeleteResult",
    "JBOFLicensedArgs",
    "JBOFLicensedResult",
    "JBOFReapplyConfigArgs",
    "JBOFReapplyConfigResult",
    "JBOFUpdateArgs",
    "JBOFUpdateResult",
]


@model
class JBOFEntry:
    id: int = Field(description="Unique identifier for the JBOF configuration.")
    description: Multiline[str] = Field(default=NotRequired, description="Optional description of the JBOF.")
    mgmt_ip1: IPvAnyAddress = Field(description="IP of first Redfish management interface.")
    mgmt_ip2: IPvAnyAddress = Field(
        default=NotRequired,
        description="Optional IP of second Redfish management interface.",
    )
    mgmt_username: str = Field(description="Redfish administrative username.")
    mgmt_password: Secret[str] = Field(description="Redfish administrative password.")
    index: int = Field(description="Index of the JBOF.  Used to determine data plane IP addresses.")
    uuid: str = Field(description="UUID of the JBOF as reported by the enclosure firmware.")


@model(omit=("id", "index", "uuid"))
class JBOFCreate(JBOFEntry):
    pass


@model(update=True)
class JBOFUpdate(JBOFCreate):
    pass


@model
class JBOFCreateArgs:
    data: JBOFCreate = Field(description="JBOF configuration data for creation.")


@model
class JBOFCreateResult:
    result: JBOFEntry = Field(description="The created JBOF configuration.")


@model
class JBOFDeleteArgs:
    id: int = Field(description="ID of the JBOF to delete.")
    force: bool = Field(default=False, description="Whether to force deletion even if the JBOF is in use.")


@model
class JBOFDeleteResult:
    result: Literal[True] = Field(description="Returns `true` when the JBOF is successfully deleted.")


@model
class JBOFLicensedArgs:
    pass


@model
class JBOFLicensedResult:
    result: int = Field(description="Number of JBOF units licensed.")


@model
class JBOFReapplyConfigArgs:
    pass


@model
class JBOFReapplyConfigResult:
    result: None = Field(description="Returns `null` when the JBOF configuration is successfully reapplied.")


@model
class JBOFUpdateArgs:
    id: int = Field(description="ID of the JBOF to update.")
    data: JBOFUpdate = Field(description="Updated JBOF configuration data.")


@model
class JBOFUpdateResult:
    result: JBOFEntry = Field(description="The updated JBOF configuration.")
