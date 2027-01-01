from typing import Literal

from middlewared.api.base import Field, model

from .nvmet_port import NVMetPortEntry
from .nvmet_subsys import NVMetSubsysEntry

__all__ = [
    "NVMetPortSubsysEntry",
    "NVMetPortSubsysCreateArgs",
    "NVMetPortSubsysCreateResult",
    "NVMetPortSubsysUpdateArgs",
    "NVMetPortSubsysUpdateResult",
    "NVMetPortSubsysDeleteArgs",
    "NVMetPortSubsysDeleteResult",
]


@model
class NVMetPortSubsysEntry:
    id: int = Field(description="Unique identifier for the port-subsystem association.")
    port: NVMetPortEntry = Field(description="NVMe-oF port that provides access to the subsystem.")
    subsys: NVMetSubsysEntry = Field(description="NVMe-oF subsystem that is accessible through the port.")


@model
class NVMetPortSubsysCreate:
    port_id: int = Field(description="ID of the NVMe-oF port to associate.")
    subsys_id: int = Field(description="ID of the NVMe-oF subsystem to make accessible.")


@model
class NVMetPortSubsysCreateArgs:
    nvmet_port_subsys_create: NVMetPortSubsysCreate = Field(
        description="Port-subsystem association configuration data for creation.",
    )


@model
class NVMetPortSubsysCreateResult:
    result: NVMetPortSubsysEntry = Field(description="The created port-subsystem association.")


@model(update=True)
class NVMetPortSubsysUpdate(NVMetPortSubsysCreate):
    pass


@model
class NVMetPortSubsysUpdateArgs:
    id: int = Field(description="ID of the port-subsystem association to update.")
    nvmet_port_subsys_update: NVMetPortSubsysUpdate = Field(
        description="Updated port-subsystem association configuration data.",
    )


@model
class NVMetPortSubsysUpdateResult:
    result: NVMetPortSubsysEntry = Field(description="The updated port-subsystem association.")


@model
class NVMetPortSubsysDeleteArgs:
    id: int = Field(description="ID of the port-subsystem association to delete.")


@model
class NVMetPortSubsysDeleteResult:
    result: Literal[True] = Field(
        description="Returns `true` when the port-subsystem association is successfully deleted.",
    )
