from typing import Literal

from middlewared.api.base import Field, model

from .nvmet_host import NVMetHostEntry
from .nvmet_subsys import NVMetSubsysEntry

__all__ = [
    "NVMetHostSubsysEntry",
    "NVMetHostSubsysCreateArgs",
    "NVMetHostSubsysCreateResult",
    "NVMetHostSubsysUpdateArgs",
    "NVMetHostSubsysUpdateResult",
    "NVMetHostSubsysDeleteArgs",
    "NVMetHostSubsysDeleteResult",
]


@model
class NVMetHostSubsysEntry:
    id: int = Field(description="Unique identifier for the host-subsystem association.")
    host: NVMetHostEntry = Field(description="NVMe-oF host that is authorized to access the subsystem.")
    subsys: NVMetSubsysEntry = Field(description="NVMe-oF subsystem that the host is authorized to access.")


@model
class NVMetHostSubsysCreate:
    host_id: int = Field(description="ID of the NVMe-oF host to authorize.")
    subsys_id: int = Field(description="ID of the NVMe-oF subsystem to grant access to.")


@model
class NVMetHostSubsysCreateArgs:
    nvmet_host_subsys_create: NVMetHostSubsysCreate = Field(
        description="Host-subsystem association configuration data for creation.",
    )


@model
class NVMetHostSubsysCreateResult:
    result: NVMetHostSubsysEntry = Field(description="The created host-subsystem association.")


@model(update=True)
class NVMetHostSubsysUpdate(NVMetHostSubsysCreate):
    pass


@model
class NVMetHostSubsysUpdateArgs:
    id: int = Field(description="ID of the host-subsystem association to update.")
    nvmet_host_subsys_update: NVMetHostSubsysUpdate = Field(
        description="Updated host-subsystem association configuration data.",
    )


@model
class NVMetHostSubsysUpdateResult:
    result: NVMetHostSubsysEntry = Field(description="The updated host-subsystem association.")


@model
class NVMetHostSubsysDeleteArgs:
    id: int = Field(description="ID of the host-subsystem association to delete.")


@model
class NVMetHostSubsysDeleteResult:
    result: Literal[True] = Field(
        description="Returns `true` when the host-subsystem association is successfully deleted.",
    )
