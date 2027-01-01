from datetime import datetime
from typing import Literal

from middlewared.api.base import (
    Field,
    NonEmptyString,
    PositiveInt,
    Secret,
    model,
)

from .cloud import BaseCloudEntry
from .common import CronModel

__all__ = [
    "CloudBackupEntry",
    "CloudBackupCreate",
    "CloudBackupUpdate",
    "CloudBackupRestoreOptions",
    "CloudBackupSnapshot",
    "CloudBackupSnapshotItem",
    "CloudBackupSyncOptions",
    "CloudBackupTransferSettingChoicesArgs",
    "CloudBackupTransferSettingChoicesResult",
    "CloudBackupCreateArgs",
    "CloudBackupCreateResult",
    "CloudBackupUpdateArgs",
    "CloudBackupUpdateResult",
    "CloudBackupDeleteArgs",
    "CloudBackupDeleteResult",
    "CloudBackupRestoreArgs",
    "CloudBackupRestoreResult",
    "CloudBackupListSnapshotsArgs",
    "CloudBackupListSnapshotsResult",
    "CloudBackupListSnapshotDirectoryArgs",
    "CloudBackupListSnapshotDirectoryResult",
    "CloudBackupDeleteSnapshotArgs",
    "CloudBackupDeleteSnapshotResult",
    "CloudBackupSyncArgs",
    "CloudBackupSyncResult",
    "CloudBackupAbortArgs",
    "CloudBackupAbortResult",
]


@model
class CloudBackupCron(CronModel):
    minute: str = "00"


@model
class CloudBackupEntry(BaseCloudEntry):
    password: Secret[NonEmptyString] = Field(description="Password for the remote repository.")
    keep_last: PositiveInt = Field(
        description="How many of the most recent backup snapshots to keep after each backup.",
    )
    transfer_setting: Literal["DEFAULT", "PERFORMANCE", "FAST_STORAGE"] = Field(
        default="DEFAULT",
        description=(
            "* DEFAULT:\n"
            "    * pack size given by `$RESTIC_PACK_SIZE` (default 16 MiB)\n"
            "    * read concurrency given by `$RESTIC_READ_CONCURRENCY` (default 2 files)\n"
            "\n"
            "* PERFORMANCE:\n"
            "    * pack size = 29 MiB\n"
            "    * read concurrency given by `$RESTIC_READ_CONCURRENCY` (default 2 files)\n"
            "\n"
            "* FAST_STORAGE:\n"
            "    * pack size = 58 MiB\n"
            "    * read concurrency = 100 files"
        ),
    )
    absolute_paths: bool = Field(
        default=False,
        description="Preserve absolute paths in each backup (cannot be set when `snapshot=True`).",
    )
    cache_path: str | None = Field(default=None, description="Cache path. If not set, performance may degrade.")
    rate_limit: PositiveInt | None = Field(
        default=None,
        description=(
            "Maximum upload/download rate in KiB/s. Passed to `restic --limit-upload` on `cloud_backup.sync` and "
            "`restic --limit-download` on `cloud_backup.restore`. `null` indicates no rate limit will be imposed.\n"
            "\n"
            "Can be overridden on a sync or restore call."
        ),
    )


@model(omit=("id", "dataset", "relative_path", "job", "locked"))
class CloudBackupCreate(CloudBackupEntry):
    credentials: int = Field(description="ID of the cloud credential to use for each backup.")


@model(update=True, omit=("absolute_paths",))
class CloudBackupUpdate(CloudBackupCreate):
    pass


@model
class CloudBackupRestoreOptions:
    exclude: list[str] = Field(
        default=[],
        description="Paths to exclude from a restore using `restic restore --exclude`.",
    )
    include: list[str] = Field(
        default=[],
        description="Paths to include in a restore using `restic restore --include`.",
    )
    rate_limit: PositiveInt | None = Field(
        default=None,
        description=(
            "Maximum download rate in KiB/s. Passed to `restic --limit-download`.\n"
            "\n"
            "If provided, overrides the task's rate limit."
        ),
    )


@model(unknown="keep")
class CloudBackupSnapshot:
    id: str = Field(description="Unique identifier for this cloud backup snapshot.")
    hostname: str = Field(description="Host that created the snapshot.")
    time: datetime = Field(description="Time at which the snapshot was created.")
    paths: list[str] = Field(description="Paths that the snapshot includes.")


@model(unknown="keep")
class CloudBackupSnapshotItem:
    name: str = Field(description="Name of the item.")
    path: str = Field(description="Item's path in the snapshot.")
    type: Literal["dir", "file"] = Field(description="Directory or file.")
    size: int | None = Field(description="Size of the file in bytes.")
    mtime: datetime = Field(description="Last modified time.")


@model
class CloudBackupSyncOptions:
    dry_run: bool = Field(
        default=False,
        description="Simulate the backup without actually writing to the remote repository.",
    )
    rate_limit: PositiveInt | None = Field(
        default=None,
        description=(
            "Maximum upload rate in KiB/s. Passed to `restic --limit-upload`.\n"
            "\n"
            "If provided, overrides the task's rate limit."
        ),
    )


@model
class CloudBackupTransferSettingChoicesArgs:
    pass


@model
class CloudBackupTransferSettingChoicesResult:
    result: list[Literal["DEFAULT", "PERFORMANCE", "FAST_STORAGE"]] = Field(
        description="All possible values for `cloud_backup.create.transfer_setting`.",
    )


@model
class CloudBackupCreateArgs:
    cloud_backup: CloudBackupCreate = Field(description="Configuration for the new cloud backup task.")


@model
class CloudBackupCreateResult:
    result: CloudBackupEntry = Field(description="The new cloud backup task.")


@model
class CloudBackupUpdateArgs:
    id: int = Field(description="ID of the cloud backup task to update.")
    data: CloudBackupUpdate = Field(description="Updated configuration data for the cloud backup task.")


@model
class CloudBackupUpdateResult:
    result: CloudBackupEntry = Field(description="The updated cloud backup task.")


@model
class CloudBackupDeleteArgs:
    id: int = Field(description="ID of the cloud backup task to delete.")


@model
class CloudBackupDeleteResult:
    result: Literal[True] = Field(description="Task successfully deleted.")


@model
class CloudBackupRestoreArgs:
    id: int = Field(description="ID of the cloud backup task.")
    snapshot_id: str = Field(pattern="^[^-]", description="ID of the snapshot to restore.")
    subfolder: str = Field(description="Path within the snapshot to restore.")
    destination_path: str = Field(description="Local path to restore to.")
    options: CloudBackupRestoreOptions = Field(
        default=CloudBackupRestoreOptions(),
        description="Additional restore options.",
    )


@model
class CloudBackupRestoreResult:
    result: None


@model
class CloudBackupListSnapshotsArgs:
    id: int = Field(description="The cloud backup task ID.")


@model
class CloudBackupListSnapshotsResult:
    result: list[CloudBackupSnapshot] = Field(description="All retained backup snapshots.")


@model
class CloudBackupListSnapshotDirectoryArgs:
    id: int = Field(description="The cloud backup task ID.")
    snapshot_id: str = Field(pattern="^[^-]", description="ID of the snapshot whose contents to list.")
    path: str = Field(pattern="^[^-]", description="Path within the snapshot to list the contents of.")


@model
class CloudBackupListSnapshotDirectoryResult:
    result: list[CloudBackupSnapshotItem] = Field(description="All files and directories at the given snapshot path.")


@model
class CloudBackupDeleteSnapshotArgs:
    id: int = Field(description="The cloud backup task ID.")
    snapshot_id: str = Field(pattern="^[^-]", description="ID of the snapshot to delete.")


@model
class CloudBackupDeleteSnapshotResult:
    result: None


@model
class CloudBackupSyncArgs:
    id: int = Field(description="The cloud backup task ID.")
    options: CloudBackupSyncOptions = Field(default_factory=CloudBackupSyncOptions, description="Sync options.")


@model
class CloudBackupSyncResult:
    result: None


@model
class CloudBackupAbortArgs:
    id: int = Field(description="ID of the cloud backup task whose backup job to abort.")


@model
class CloudBackupAbortResult:
    result: bool = Field(description="The backup was successfully aborted.")
