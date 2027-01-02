from typing import Literal

from middlewared.api.base import Field, model

__all__ = [
    "iSCSITargetToExtentEntry",
    "iSCSITargetToExtentCreateArgs",
    "iSCSITargetToExtentCreateResult",
    "iSCSITargetToExtentUpdateArgs",
    "iSCSITargetToExtentUpdateResult",
    "iSCSITargetToExtentDeleteArgs",
    "iSCSITargetToExtentDeleteResult",
]


@model
class iSCSITargetToExtentEntry:
    id: int = Field(description="Unique identifier for the target-to-extent association.")
    target: int = Field(description="ID of the iSCSI target to associate with the extent.")
    lunid: int = Field(description="Logical Unit Number (LUN) ID for presenting the extent to the target.")
    extent: int = Field(description="ID of the iSCSI extent to associate with the target.")


@model(omit=("id",))
class IscsiTargetToExtentCreate(iSCSITargetToExtentEntry):
    lunid: int | None = Field(
        default=None,
        description="LUN ID to assign or `null` to auto-assign the next available LUN.",
    )


@model
class iSCSITargetToExtentCreateArgs:
    iscsi_target_to_extent_create: IscsiTargetToExtentCreate = Field(
        description="Target-to-extent association configuration data for creation.",
    )


@model
class iSCSITargetToExtentCreateResult:
    result: iSCSITargetToExtentEntry = Field(description="The created target-to-extent association.")


@model(update=True)
class IscsiTargetToExtentUpdate(iSCSITargetToExtentEntry):
    pass


@model
class iSCSITargetToExtentUpdateArgs:
    id: int = Field(description="ID of the target-to-extent association to update.")
    iscsi_target_to_extent_update: IscsiTargetToExtentUpdate = Field(
        description="Updated target-to-extent association configuration data.",
    )


@model
class iSCSITargetToExtentUpdateResult:
    result: iSCSITargetToExtentEntry = Field(description="The updated target-to-extent association.")


@model
class iSCSITargetToExtentDeleteArgs:
    id: int = Field(description="ID of the target-to-extent association to delete.")
    force: bool = Field(default=False, description="Whether to force deletion even if the association is in use.")


@model
class iSCSITargetToExtentDeleteResult:
    result: Literal[True] = Field(
        description="Returns `true` when the target-to-extent association is successfully deleted.",
    )


@model
class IscsiTargetToExtentRemoveArgs:
    name: str = Field(description="Name of the target-to-extent association to remove.")


@model
class IscsiTargetToExtentRemoveResult:
    result: None = Field(description="Returns `null` when the target-to-extent association is successfully removed.")
