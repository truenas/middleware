from middlewared.api.base import (
    Field,
    model,
)

from .replication import ReplicationEntry

__all__ = [
    "ReplicationRestoreOptions",
    "ReplicationRestoreArgs",
    "ReplicationRestoreResult",
]


@model
class ReplicationRestoreOptions:
    name: str = Field(description="Name for the restored replication task.")
    target_dataset: str = Field(description="Dataset path where the replication should be restored to.")


@model
class ReplicationRestoreArgs:
    id: int = Field(description="ID of the replication task to restore.")
    replication_restore: ReplicationRestoreOptions = Field(
        description="Configuration options for restoring the replication task.",
    )


@model
class ReplicationRestoreResult:
    result: ReplicationEntry = Field(description="The restored replication task configuration.")
