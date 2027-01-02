from datetime import datetime
from typing import Literal

from middlewared.api.base import (
    Field,
    Multiline,
    NotRequired,
    Secret,
    model,
    single_argument_args,
    single_argument_result,
)

__all__ = [
    "VMWareEntry",
    "VMWareCreateArgs",
    "VMWareCreateResult",
    "VMWareUpdateArgs",
    "VMWareUpdateResult",
    "VMWareDeleteArgs",
    "VMWareDeleteResult",
    "VMWareGetDatastoresArgs",
    "VMWareGetDatastoresResult",
    "VMWareMatchDatastoresWithDatasetsArgs",
    "VMWareMatchDatastoresWithDatasetsResult",
    "VMWareDatasetHasVmsArgs",
    "VMWareDatasetHasVmsResult",
]


@model
class VMWareEntryState:
    state: Literal["PENDING", "SUCCESS", "ERROR", "BLOCKED"] = Field(
        default=NotRequired,
        description=(
            "VMware host state.\n"
            "\n"
            "* `PENDING`: No snapshot operation on the host was performed yet\n"
            "* `SUCCESS`: The last snapshot operation on the host was successful\n"
            "* `ERROR`: The last snapshot operation on the host failed\n"
            "* `BLOCKED`: Network activity is blocked"
        ),
    )
    error: Multiline[str] = Field(default=NotRequired, description="Error text (if any).")
    datetime_: datetime = Field(api_name="datetime", default=NotRequired, description="State update datetime.")


@model
class VMWareEntry:
    id: int = Field(description="Unique identifier for the VMware configuration.")
    datastore: str = Field(description="Valid datastore name which exists on the VMWare host.")
    filesystem: str = Field(description="ZFS filesystem or dataset to use for VMware storage.")
    hostname: str = Field(
        description=(
            "Valid IP address / hostname of a VMWare host. When clustering, this is the vCenter server for the cluster."
        ),
    )
    username: str = Field(description="Credentials used to authorize access to the VMWare host.")
    password: Secret[str] = Field(description="Password for VMware host authentication.")
    state: VMWareEntryState = Field(description="Current connection and synchronization state with the VMware host.")


@model(omit=("id", "state"))
class VMWareCreate(VMWareEntry):
    pass


@model
class VMWareCreateArgs:
    vmware_create: VMWareCreate = Field(description="Configuration for creating a new VMware integration.")


@model
class VMWareCreateResult:
    result: VMWareEntry = Field(description="The newly created VMware integration configuration.")


@model(update=True)
class VMWareUpdate(VMWareCreate):
    pass


@model
class VMWareUpdateArgs:
    id: int = Field(description="ID of the VMware configuration to update.")
    vmware_update: VMWareUpdate = Field(description="Updated configuration for the VMware integration.")


@model
class VMWareUpdateResult:
    result: VMWareEntry = Field(description="The updated VMware integration configuration.")


@model
class VMWareDeleteArgs:
    id: int = Field(description="ID of the VMware configuration to delete.")


@model
class VMWareDeleteResult:
    result: Literal[True] = Field(description="Always returns true on successful VMware configuration deletion.")


@single_argument_args("vmware-creds")
@model
class VMWareGetDatastoresArgs:
    hostname: str = Field(description="IP address or hostname of the VMware host or vCenter server.")
    username: str = Field(description="Username for VMware host authentication.")
    password: Secret[str] = Field(description="Password for VMware host authentication.")


@model
class VMWareGetDatastoresResult:
    result: list[str] = Field(description="Array of available datastore names on the VMware host.")


@single_argument_args("vmware-creds")
@model
class VMWareMatchDatastoresWithDatasetsArgs:
    hostname: str = Field(description="IP address or hostname of the VMware host or vCenter server.")
    username: str = Field(description="Username for VMware host authentication.")
    password: Secret[str] = Field(description="Password for VMware host authentication.")


@single_argument_result
@model
class VMWareMatchDatastoresWithDatasetsResult:
    datastores: list["VMWareMatchDatastoresWithDatasetsResultDatastore"] = Field(
        description="Array of VMware datastores with their matching local filesystems.",
    )
    filesystems: list["VMWareMatchDatastoresWithDatasetsResultFilesystem"] = Field(
        description="Array of local filesystems that can be used for VMware storage.",
    )


@model
class VMWareMatchDatastoresWithDatasetsResultDatastore:
    name: str = Field(description="Name of the VMware datastore.")
    description: Multiline[str] = Field(description="Human-readable description of the datastore.")
    filesystems: list[str] = Field(
        description="Array of local filesystem names that can provide storage for this datastore.",
    )


@model
class VMWareMatchDatastoresWithDatasetsResultFilesystem:
    type: Literal["FILESYSTEM", "VOLUME"] = Field(
        description="Type of storage - FILESYSTEM for ZFS datasets, VOLUME for ZFS volumes.",
    )
    name: str = Field(description="Name of the local filesystem or volume.")
    description: Multiline[str] = Field(description="Human-readable description of the filesystem or volume.")


@model
class VMWareDatasetHasVmsArgs:
    dataset: str = Field(description="ZFS dataset path to check for VMware virtual machines.")
    recursive: bool = Field(description="Whether to check child datasets recursively.")


@model
class VMWareDatasetHasVmsResult:
    result: bool = Field(description="Whether the dataset contains VMware virtual machines.")
