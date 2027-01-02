from typing import Literal

from middlewared.api.base import Field, Multiline, model

__all__ = [
    "iSCSITargetAuthorizedInitiatorEntry",
    "iSCSITargetAuthorizedInitiatorCreateArgs",
    "iSCSITargetAuthorizedInitiatorCreateResult",
    "iSCSITargetAuthorizedInitiatorUpdateArgs",
    "iSCSITargetAuthorizedInitiatorUpdateResult",
    "iSCSITargetAuthorizedInitiatorDeleteArgs",
    "iSCSITargetAuthorizedInitiatorDeleteResult",
]


@model
class iSCSITargetAuthorizedInitiatorEntry:
    id: int = Field(description="Unique identifier for the authorized initiator group.")
    initiators: list[str] = Field(
        default=[],
        description=(
            "Array of iSCSI Qualified Names (IQNs) or IP addresses of authorized initiators. An empty list allows all "
            "initiators."
        ),
    )
    comment: Multiline[str] = Field(
        default="",
        description="Optional comment describing the authorized initiator group.",
    )


@model(omit=("id",))
class IscsiInitiatorCreate(iSCSITargetAuthorizedInitiatorEntry):
    pass


@model
class iSCSITargetAuthorizedInitiatorCreateArgs:
    iscsi_initiator_create: IscsiInitiatorCreate = Field(
        description="Authorized initiator group configuration data for creation.",
    )


@model
class iSCSITargetAuthorizedInitiatorCreateResult:
    result: iSCSITargetAuthorizedInitiatorEntry = Field(
        description="The created authorized initiator group configuration.",
    )


@model(update=True)
class IscsiInitiatorUpdate(iSCSITargetAuthorizedInitiatorEntry):
    pass


@model
class iSCSITargetAuthorizedInitiatorUpdateArgs:
    id: int = Field(description="ID of the authorized initiator group to update.")
    iscsi_initiator_update: IscsiInitiatorUpdate = Field(
        description="Updated authorized initiator group configuration data.",
    )


@model
class iSCSITargetAuthorizedInitiatorUpdateResult:
    result: iSCSITargetAuthorizedInitiatorEntry = Field(
        description="The updated authorized initiator group configuration.",
    )


@model
class iSCSITargetAuthorizedInitiatorDeleteArgs:
    id: int = Field(description="ID of the authorized initiator group to delete.")


@model
class iSCSITargetAuthorizedInitiatorDeleteResult:
    result: Literal[True] = Field(
        description="Returns `true` when the authorized initiator group is successfully deleted.",
    )
