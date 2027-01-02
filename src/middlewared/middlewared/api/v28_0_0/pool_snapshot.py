from abc import ABC
from datetime import datetime
from typing import Annotated, Any, Literal

from zettarepl.snapshot.name import validate_snapshot_naming_schema

from middlewared.api.base import (
    Before,
    Field,
    JsonSchemaExtra,
    Limits,
    LongString,
    Multiline,
    NonEmptyString,
    NotRequired,
    OneOf,
    model,
    single_argument_args,
)
from middlewared.plugins.zfs_.validation_utils import validate_snapshot_name

__all__ = [
    "PoolSnapshotEntry",
    "PoolSnapshotCloneArgs",
    "PoolSnapshotCloneResult",
    "PoolSnapshotCreateArgs",
    "PoolSnapshotCreateResult",
    "PoolSnapshotDeleteArgs",
    "PoolSnapshotDeleteResult",
    "PoolSnapshotHoldArgs",
    "PoolSnapshotHoldResult",
    "PoolSnapshotReleaseArgs",
    "PoolSnapshotReleaseResult",
    "PoolSnapshotRollbackArgs",
    "PoolSnapshotRollbackResult",
    "PoolSnapshotUpdateArgs",
    "PoolSnapshotUpdateResult",
    "PoolSnapshotRenameArgs",
    "PoolSnapshotRenameResult",
]


def _validate_snapshot_name(v: str) -> str:
    if not validate_snapshot_name(v):
        raise ValueError("Please provide a valid snapshot name according to ZFS standards i.e <dataset>@<snapshot>")
    return v


def validate_snapshot_naming_schema_and_return(value: NonEmptyString):
    validate_snapshot_naming_schema(value)
    return value


ReplicationSnapshotNamingSchema = Annotated[NonEmptyString, validate_snapshot_naming_schema_and_return]
SNAPSHOT_NAME = Annotated[
    NonEmptyString,
    Before(_validate_snapshot_name),
]
UserPropertyKey = Annotated[
    str,
    Limits(pattern=".*:.*"),
    JsonSchemaExtra(
        description="ZFS user property key in namespace:property format (e.g., "
        "'custom:backup_policy', 'org:created_by')."
    ),
]


@model
class PoolSnapshotEntryPropertyFields:
    value: Multiline[LongString] = Field(description="Current effective value of the ZFS property as a string.")
    rawvalue: Multiline[LongString] = Field(description="Raw string value of the ZFS property as stored.")
    source: Literal["NONE", "DEFAULT", "LOCAL", "TEMPORARY", "INHERITED", "RECEIVED"] = Field(
        description=(
            "Source of the property value.\n"
            "\n"
            "* `NONE`: Property is not set\n"
            "* `DEFAULT`: Using ZFS default value\n"
            "* `LOCAL`: Set locally on this snapshot\n"
            "* `TEMPORARY`: Temporary override value\n"
            "* `INHERITED`: Inherited from parent dataset\n"
            "* `RECEIVED`: Set by ZFS receive operation"
        ),
    )
    parsed: Any = Field(description="Property value parsed into the appropriate type (string, boolean, integer, etc.).")


@model
class PoolSnapshotHoldTag:
    truenas: int = Field(default=NotRequired, description="Present if a hold has been placed on the snapshot.")


@model
class PoolSnapshotRetentionPST:
    datetime_: datetime = Field(
        api_name="datetime",
        description="Timestamp when the snapshot will be eligible for removal.",
    )
    source: Literal["periodic_snapshot_task"] = Field(
        description="Indicates retention is managed by a periodic snapshot task.",
    )
    periodic_snapshot_task_id: int = Field(description="ID of the periodic snapshot task managing this retention.")


@model
class PoolSnapshotRetentionProperty:
    datetime_: datetime = Field(
        api_name="datetime",
        description="Timestamp when the snapshot will be eligible for removal.",
    )
    source: Literal["property"] = Field(description="Indicates retention is managed by ZFS properties.")


@model
class PoolSnapshotEntry:
    id: str = Field(description="Full snapshot identifier including dataset and snapshot name.")
    properties: dict[str, PoolSnapshotEntryPropertyFields] = Field(
        description="Object mapping ZFS property names to their values and metadata.",
    )
    pool: str = Field(description="Name of the ZFS pool containing this snapshot.")
    name: str = Field(description="Full name of the snapshot including dataset path.")
    type: Literal["SNAPSHOT"] = Field(description="Type identifier indicating this is a ZFS snapshot.")
    snapshot_name: str = Field(description="Just the snapshot name portion without the dataset path.")
    dataset: str = Field(description="Name of the dataset this snapshot was taken from.")
    createtxg: str = Field(description="Transaction group ID when the snapshot was created.")
    holds: PoolSnapshotHoldTag = Field(default=NotRequired, description="Returned when options.extra.holds is set.")
    retention: Annotated[PoolSnapshotRetentionPST | PoolSnapshotRetentionProperty, OneOf("source")] | None = Field(
        default=NotRequired, description="Returned when options.extra.retention is set."
    )


@model(omit=("holds", "retention"))
class PoolSnapshotCreateUpdateEntry(PoolSnapshotEntry):
    pass


@model
class PoolSnapshotCreateTemplate(ABC):
    dataset: NonEmptyString = Field(description="Name of the dataset to create a snapshot of.")
    recursive: bool = Field(default=False, description="Whether to recursively snapshot child datasets.")
    exclude: list[str] = Field(default=[], description="Array of dataset patterns to exclude from recursive snapshots.")
    vmware_sync: bool = Field(default=False, description="Whether to sync VMware VMs before taking the snapshot.")
    suspend_vms: bool = Field(default=False, description="Temporarily suspend VMs before taking snapshot.")
    properties: dict = Field(
        default={},
        description="Object mapping ZFS property names to values to set on the snapshot.",
    )


@model
class PoolSnapshotCreateWithName(PoolSnapshotCreateTemplate):
    name: NonEmptyString = Field(description="Explicit name for the snapshot.")


@model
class PoolSnapshotCreateWithSchema(PoolSnapshotCreateTemplate):
    naming_schema: ReplicationSnapshotNamingSchema = Field(
        description="Naming schema pattern to generate the snapshot name automatically.",
    )


@model
class PoolSnapshotDeleteOptions:
    defer: bool = Field(default=False, description="Defer deletion of the snapshot.")
    recursive: bool = Field(default=False, description="Whether to recursively delete child snapshots.")


@model
class PoolSnapshotHoldOptions:
    recursive: bool = Field(default=False, description="Hold snapshots recursively.")


@model
class PoolSnapshotReleaseOptions:
    recursive: bool = Field(
        default=False,
        description=(
            "Whether to recursively release holds on child snapshots. Only the tags that are present on the parent "
            "snapshot will be removed."
        ),
    )


@model
class PoolSnapshotRollbackOptions:
    recursive: bool = Field(
        default=False,
        description="Destroy any snapshots more recent than the one specified.",
    )
    recursive_clones: bool = Field(default=False, description="Just like `recursive`, but also destroy any clones.")
    force: bool = Field(default=False, description="Force unmount of any clones.")
    recursive_rollback: bool = Field(
        default=False,
        description=(
            "Do a complete recursive rollback of each child snapshot for `id`. If any child does not have specified "
            "snapshot, this operation will fail."
        ),
    )


@model
class PoolSnapshotUserPropertyUpdate:
    key: UserPropertyKey = Field(description="The property name in namespace:property format.")
    value: Multiline[LongString] = Field(description="The new value to assign to the user property.")


@model
class PoolSnapshotUpdate:
    user_properties_update: list[PoolSnapshotUserPropertyUpdate] = Field(
        default=[],
        description="User properties to set. Snapshot user properties cannot be changed, so the call fails.",
    )
    user_properties_remove: list[UserPropertyKey] = Field(
        default=[],
        description="User properties to remove. Snapshot user properties cannot be changed, so the call fails.",
    )


@single_argument_args("data")
@model
class PoolSnapshotCloneArgs:
    snapshot: NonEmptyString = Field(description="Full name of the snapshot to clone from.")
    dataset_dst: NonEmptyString = Field(description="Name for the new dataset created from the snapshot.")
    dataset_properties: dict = Field(
        default={},
        description="Object mapping ZFS property names to values to set on the cloned dataset.",
    )


@model
class PoolSnapshotCloneResult:
    result: Literal[True] = Field(description="Clone succeeded.")


@model
class PoolSnapshotCreateArgs:
    data: PoolSnapshotCreateWithName | PoolSnapshotCreateWithSchema = Field(
        description="Configuration for creating a snapshot with either an explicit name or naming schema.",
    )


@model
class PoolSnapshotCreateResult:
    result: PoolSnapshotCreateUpdateEntry = Field(description="Information about the newly created snapshot.")


@model
class PoolSnapshotDeleteArgs:
    id: str = Field(description="ID of the snapshot to delete.")
    options: PoolSnapshotDeleteOptions = Field(
        default_factory=PoolSnapshotDeleteOptions,
        description="Options for controlling snapshot deletion behavior.",
    )


@model
class PoolSnapshotDeleteResult:
    result: Literal[True] = Field(description="Indicates successful snapshot deletion.")


@model
class PoolSnapshotHoldArgs:
    id: str = Field(description="ID of the snapshot to hold.")
    options: PoolSnapshotHoldOptions = Field(
        default_factory=PoolSnapshotHoldOptions,
        description="Options for controlling snapshot hold behavior.",
    )


@model
class PoolSnapshotHoldResult:
    result: None = Field(description="Returns `null` on successful snapshot hold.")


@model
class PoolSnapshotReleaseArgs:
    id: str = Field(description="ID of the held snapshot to release.")
    options: PoolSnapshotReleaseOptions = Field(
        default_factory=PoolSnapshotReleaseOptions,
        description="Options for controlling snapshot release behavior.",
    )


@model
class PoolSnapshotReleaseResult:
    result: None = Field(description="Returns `null` on successful snapshot release.")


@model
class PoolSnapshotRollbackArgs:
    id: str = Field(description="ID of the snapshot to rollback to.")
    options: PoolSnapshotRollbackOptions = Field(
        default_factory=PoolSnapshotRollbackOptions,
        description="Options for controlling snapshot rollback behavior.",
    )


@model
class PoolSnapshotRollbackResult:
    result: None = Field(description="Returns `null` on successful snapshot rollback.")


@model
class PoolSnapshotUpdateArgs:
    id: str = Field(description="ID of the snapshot to update.")
    data: PoolSnapshotUpdate = Field(description="The property updates to apply to the snapshot.")


@model
class PoolSnapshotUpdateResult:
    result: PoolSnapshotCreateUpdateEntry = Field(description="Information about the updated snapshot.")


@model
class PoolSnapshotRenameOptions:
    new_name: SNAPSHOT_NAME = Field(description="The new name for the snapshot.")
    force: bool = Field(
        default=False,
        description=(
            "This operation does not check whether the dataset is currently in use. Renaming an active dataset may "
            "disrupt SMB shares, iSCSI targets, snapshots, replication, and other services.\n"
            "\n"
            "Set `force` only if you understand and accept the risks."
        ),
    )
    recursive: bool = Field(default=False, description="Recursively rename the snapshots of all descendant resources.")


@model
class PoolSnapshotRenameArgs:
    id: NonEmptyString = Field(description="Current ID of the snapshot to rename.")
    options: PoolSnapshotRenameOptions = Field(
        description="The rename operation options including the new name and force flag.",
    )


@model
class PoolSnapshotRenameResult:
    result: None = Field(description="Returns `null` on successful snapshot rename.")
