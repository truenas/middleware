from typing import Any, Literal

from middlewared.api.base import (
    Field,
    FullAdmin,
    LongNonEmptyString,
    Multiline,
    NonEmptyString,
    PositiveInt,
    Secret,
    TimeString,
    model,
    single_argument_args,
)

from .cloud import BaseCloudEntry, CloudTaskAttributes, CloudTaskAttributesBase
from .filesystem_compatibility import FilesystemCompatibilityPathConsumer

__all__ = [
    "CloudTaskAttributes",
    "CloudTaskAttributesBase",
    "CloudSyncEntry",
    "CloudSyncCreate",
    "CloudSyncUpdate",
    "CloudSyncSyncOptions",
    "CloudSyncProvider",
    "CloudSyncProviderTaskSchemaItem",
    "RestoreOpts",
    "CloudSyncOptions",
    "CloudSyncPathCompatibilityChecksArgs",
    "CloudSyncPathCompatibilityChecksResult",
    "CloudSyncCreateArgs",
    "CloudSyncCreateResult",
    "CloudSyncRestoreArgs",
    "CloudSyncRestoreResult",
    "CloudSyncUpdateArgs",
    "CloudSyncUpdateResult",
    "CloudSyncDeleteArgs",
    "CloudSyncDeleteResult",
    "CloudSyncCreateBucketArgs",
    "CloudSyncCreateBucketResult",
    "CloudSyncListBucketsArgs",
    "CloudSyncListBucketsResult",
    "CloudSyncListDirectory",
    "CloudSyncListDirectoryArgs",
    "CloudSyncListDirectoryResult",
    "CloudSyncSyncArgs",
    "CloudSyncSyncResult",
    "CloudSyncSyncOnetimeArgs",
    "CloudSyncSyncOnetimeResult",
    "CloudSyncAbortArgs",
    "CloudSyncAbortResult",
    "CloudSyncProvidersArgs",
    "CloudSyncProvidersResult",
    "CloudSyncOneDriveListDrivesArgs",
    "CloudSyncOneDriveListDrivesResult",
    "CloudSyncOneDriveListDrivesDrive",
]


@model
class CloudSyncBwlimit:
    time: TimeString = Field(description="Time at which the bandwidth limit takes effect in 24-hour format.")
    bandwidth: PositiveInt | None = Field(description="Bandwidth limit in bytes per second (upload and download).")


@model
class CloudSyncEntry(BaseCloudEntry):
    bwlimit: list[CloudSyncBwlimit] = Field(default_factory=list, description="Schedule of bandwidth limits.")
    transfers: PositiveInt | None = Field(
        default=None,
        description="Maximum number of parallel file transfers. `null` for default.",
    )

    direction: Literal["PUSH", "PULL"] = Field(
        description=(
            "Direction of the cloud sync operation.\n"
            "\n"
            "* `PUSH`: Upload local files to cloud storage\n"
            "* `PULL`: Download files from cloud storage to local storage"
        ),
    )
    transfer_mode: Literal["SYNC", "COPY", "MOVE"] = Field(
        description=(
            "How files are transferred between local and cloud storage.\n"
            "\n"
            "* `SYNC`: Synchronize directories (add new, update changed, remove deleted)\n"
            "* `COPY`: Copy files without removing any existing files\n"
            "* `MOVE`: Move files (copy then delete from source)"
        ),
    )

    encryption: bool = Field(default=False, description="Whether to encrypt files before uploading to cloud storage.")
    filename_encryption: bool = Field(
        default=False,
        description="Whether to encrypt filenames in addition to file contents.",
    )
    encryption_password: Secret[str] = Field(
        default="",
        description="Password for client-side encryption. Empty string if encryption is disabled.",
    )
    encryption_salt: Secret[str] = Field(
        default="",
        description="Salt value for encryption key derivation. Empty string if encryption is disabled.",
    )

    create_empty_src_dirs: bool = Field(
        default=False,
        description="Whether to create empty directories in the destination that exist in the source.",
    )
    follow_symlinks: bool = Field(
        default=False,
        description="Whether to follow symbolic links and sync the files they point to.",
    )


@model(omit=("id", "dataset", "relative_path", "job", "locked"))
class CloudSyncCreate(CloudSyncEntry):
    credentials: int = Field(description="ID of the cloud credential.")


@model
class CloudSyncOptions:
    force_path_conflicts: bool = Field(
        default=True,  # FIXME: Set to False when UI part is ready
        description="Proceed even if the path is also used by another conflicting consumer. Without it, such a path is "
        "rejected and the conflicting consumers are named.",
    )


@model
class CloudSyncPathCompatibilityChecksArgs:
    paths: list[NonEmptyString] = Field(description="The host paths a cloud sync task wants to use.")


@model
class CloudSyncPathCompatibilityChecksResult:
    result: dict[str, list[FilesystemCompatibilityPathConsumer]] = Field(
        description="Every path with the consumers that conflict with a cloud sync task on it. "
        "The list is empty when none does.",
    )


@model
class CloudSyncCreateArgs:
    cloud_sync_create: CloudSyncCreate = Field(description="Cloud sync task configuration data.")
    options: CloudSyncOptions = Field(default=CloudSyncOptions(), description="Options for the path the task uses.")


@model
class CloudSyncCreateResult:
    result: CloudSyncEntry = Field(description="The created cloud sync task configuration.")


@model
class RestoreOpts:
    description: Multiline[str] = Field(default="", description="Description for the restore operation.")
    transfer_mode: Literal["SYNC", "COPY"] = Field(description="Transfer mode for the restore operation.")
    path: NonEmptyString = Field(description="Local path where files will be restored.")


@model
class CloudSyncRestoreArgs:
    id: int = Field(description="ID of the cloud sync task to restore from.")
    opts: RestoreOpts = Field(description="Restore operation configuration options.")


@model
class CloudSyncRestoreResult:
    result: CloudSyncEntry = Field(description="The created restore task configuration.")


@model(update=True)
class CloudSyncUpdate(CloudSyncCreate):
    pass


@model
class CloudSyncUpdateArgs:
    id: int = Field(description="ID of the cloud sync task to update.")
    cloud_sync_update: CloudSyncUpdate = Field(description="Updated cloud sync task configuration data.")
    options: CloudSyncOptions = Field(default=CloudSyncOptions(), description="Options for the path the task uses.")


@model
class CloudSyncUpdateResult:
    result: CloudSyncEntry = Field(description="The updated cloud sync task configuration.")


@model
class CloudSyncDeleteArgs:
    id: int = Field(description="ID of the cloud sync task to delete.")


@model
class CloudSyncDeleteResult:
    result: Literal[True] = Field(description="Returns `true` when the cloud sync task is successfully deleted.")


@model
class CloudSyncCreateBucketArgs:
    credentials_id: int = Field(description="ID of the cloud credential to use for bucket creation.")
    name: str = Field(description="Name for the new bucket.")


@model
class CloudSyncCreateBucketResult:
    result: None = Field(description="Returns `null` when the bucket is successfully created.")


@model
class CloudSyncListBucketsArgs:
    credentials_id: int = Field(description="ID of the cloud credential to use for listing buckets.")


@model
class CloudSyncListBucketsResult:
    result: list[dict[str, Any]] = Field(description="Array of bucket information objects.")


@model
class CloudSyncListDirectory:
    credentials: int = Field(description="ID of the cloud credential to use for directory listing.")
    encryption: bool = Field(default=False, description="Whether files are encrypted in cloud storage.")
    filename_encryption: bool = Field(default=False, description="Whether filenames are encrypted in cloud storage.")
    encryption_password: Secret[str] = Field(default="", description="Password for decrypting files and filenames.")
    encryption_salt: Secret[str] = Field(default="", description="Salt value for encryption key derivation.")
    attributes: CloudTaskAttributes = Field(description="Cloud provider-specific attributes for the listing operation.")
    args: FullAdmin[str] = Field(
        default="",
        description="Additional arguments for the directory listing command.",
    )


@model
class CloudSyncListDirectoryArgs:
    cloud_sync_ls: CloudSyncListDirectory = Field(description="Parameters describing the remote directory to list.")


@model
class CloudSyncListDirectoryResult:
    result: list[dict[str, Any]] = Field(description="Array of file and directory information objects.")


@model
class CloudSyncSyncOptions:
    dry_run: bool = Field(default=False, description="Whether to perform a dry run without making actual changes.")


@model
class CloudSyncSyncArgs:
    id: int = Field(description="ID of the cloud sync task to run.")
    cloud_sync_sync_options: CloudSyncSyncOptions = Field(
        default_factory=CloudSyncSyncOptions,
        description="Options for the sync operation.",
    )


@model
class CloudSyncSyncResult:
    result: None = Field(description="Returns `null` when the sync operation is successfully started.")


@model
class CloudSyncSyncOnetimeArgs:
    cloud_sync_sync_onetime: CloudSyncCreate = Field(
        description="Cloud sync task configuration for one-time execution.",
    )
    cloud_sync_sync_onetime_options: CloudSyncSyncOptions = Field(
        default_factory=CloudSyncSyncOptions,
        description="Options for the one-time sync operation.",
    )


@model
class CloudSyncSyncOnetimeResult:
    result: None = Field(description="Returns `null` when the one-time sync operation is successfully started.")


@model
class CloudSyncAbortArgs:
    id: int = Field(description="ID of the cloud sync task to abort.")


@model
class CloudSyncAbortResult:
    result: bool = Field(description="Returns `true` if the sync operation was successfully aborted.")


@model
class CloudSyncProvidersArgs:
    pass


@model
class CloudSyncProvidersResult:
    result: list["CloudSyncProvider"] = Field(
        description="Array of available cloud sync providers and their configurations.",
    )


@model
class CloudSyncProvider:
    name: str = Field(description="Internal name identifier for the cloud provider.")
    title: str = Field(description="Human-readable title for the cloud provider.")
    credentials_oauth: str | None = Field(description="OAuth setup URL for the provider or `null` if not OAuth-based.")
    buckets: bool = Field(description="Set to `true` if provider supports buckets.")
    bucket_title: str | None = Field(
        description="Title for bucket concept in this provider or `null` if not applicable.",
    )
    task_schema: list["CloudSyncProviderTaskSchemaItem"] = Field(description="JSON schema for task attributes.")


@model
class CloudSyncProviderTaskSchemaItem:
    property: str = Field(description="Name of the schema property for task configuration.")


@single_argument_args("onedrive_list_drives")
@model
class CloudSyncOneDriveListDrivesArgs:
    client_id: Secret[str] = Field(default="", description="OAuth client ID for OneDrive API access.")
    client_secret: Secret[str] = Field(default="", description="OAuth client secret for OneDrive API access.")
    token: Secret[Multiline[LongNonEmptyString]] = Field(description="OAuth access token for OneDrive authentication.")


@model
class CloudSyncOneDriveListDrivesResult:
    result: list["CloudSyncOneDriveListDrivesDrive"] = Field(description="Array of available OneDrive drives.")


@model
class CloudSyncOneDriveListDrivesDrive:
    drive_id: str = Field(description="OneDrive drive identifier.")
    drive_type: Literal["PERSONAL", "BUSINESS", "DOCUMENT_LIBRARY"] = Field(description="Type of OneDrive.")
    name: str = Field(description="Display name of the OneDrive.")
    description: Multiline[str] = Field(description="Description of the OneDrive.")
