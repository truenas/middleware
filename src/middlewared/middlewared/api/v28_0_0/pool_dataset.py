from typing import Annotated, Any, Literal, Union

from middlewared.api.base import (
    Before,
    Field,
    Limits,
    Multiline,
    NonEmptyString,
    NotRequired,
    OneOf,
    Secret,
    model,
    single_argument_args,
    single_argument_result,
)
from middlewared.plugins.zfs_.validation_utils import validate_dataset_name

from .common import QueryFilters, QueryOptions
from .pool import PoolAttachment, PoolCreateEncryptionOptions, PoolProcess
from .zfs_tier import TierInfo

__all__ = [
    "PoolDatasetEntry",
    "PoolDatasetAttachmentsArgs",
    "PoolDatasetAttachmentsResult",
    "PoolDatasetCreateArgs",
    "PoolDatasetCreateResult",
    "PoolDatasetDetailsArgs",
    "PoolDatasetDetailsResult",
    "PoolDatasetEncryptionSummaryArgs",
    "PoolDatasetEncryptionSummaryResult",
    "PoolDatasetExportKeysArgs",
    "PoolDatasetExportKeysResult",
    "PoolDatasetExportKeysForReplicationArgs",
    "PoolDatasetExportKeysForReplicationResult",
    "PoolDatasetExportKeyArgs",
    "PoolDatasetExportKeyResult",
    "PoolDatasetLockArgs",
    "PoolDatasetLockResult",
    "PoolDatasetUnlockArgs",
    "PoolDatasetUnlockResult",
    "PoolDatasetInsertOrUpdateEncryptedRecordArgs",
    "PoolDatasetInsertOrUpdateEncryptedRecordResult",
    "PoolDatasetChangeKeyArgs",
    "PoolDatasetChangeKeyResult",
    "PoolDatasetInheritParentEncryptionPropertiesArgs",
    "PoolDatasetInheritParentEncryptionPropertiesResult",
    "PoolDatasetChecksumChoicesArgs",
    "PoolDatasetChecksumChoicesResult",
    "PoolDatasetCompressionChoicesArgs",
    "PoolDatasetCompressionChoicesResult",
    "PoolDatasetRecommendedZvolBlocksizeArgs",
    "PoolDatasetRecommendedZvolBlocksizeResult",
    "PoolDatasetProcessesArgs",
    "PoolDatasetProcessesResult",
    "PoolDatasetGetQuotaArgs",
    "PoolDatasetGetQuotaResult",
    "PoolDatasetSetQuotaArgs",
    "PoolDatasetSetQuotaResult",
    "PoolDatasetRecordsizeChoicesArgs",
    "PoolDatasetRecordsizeChoicesResult",
    "PoolDatasetUpdateArgs",
    "PoolDatasetUpdateResult",
    "PoolDatasetDeleteArgs",
    "PoolDatasetDeleteResult",
    "PoolDatasetDestroySnapshotsArgs",
    "PoolDatasetDestroySnapshotsResult",
    "PoolDatasetPromoteArgs",
    "PoolDatasetPromoteResult",
    "PoolDatasetRenameArgs",
    "PoolDatasetRenameResult",
    "PoolDatasetChangeKeyOptions",
    "PoolDatasetEncryptionSummary",
    "PoolDatasetEncryptionSummaryOptions",
    "PoolDatasetLockOptions",
    "PoolDatasetUnlock",
    "PoolDatasetUnlockOptions",
]


def _validate_dataset_name(v: str) -> str:
    if not validate_dataset_name(v):
        raise ValueError("Please provide a valid dataset name according to ZFS standards")
    return v


ZFS_MAX_DATASET_NAME_LEN = 200  # It's really 256, but we should leave some space for snapshot names
DATASET_NAME = Annotated[
    NonEmptyString,
    Before(_validate_dataset_name),
]


@model(update=True)
class PoolDatasetEntryProperty:
    parsed: Any = Field(
        description="The ZFS property value parsed into the appropriate type (string, boolean, integer, etc.).",
    )
    rawvalue: Multiline[str] | None = Field(
        description="The raw string value of the ZFS property as stored in the pool. Can be null if not set.",
    )
    value: Multiline[str] | None = Field(
        description="The current effective value of the ZFS property as a string. Can be null if inherited or not set.",
    )
    source: str | None = Field(
        examples=["LOCAL", "INHERITED", "DEFAULT"],
        description="Indicates where the property value originates from.",
    )
    source_info: Any = Field(
        description="Additional metadata about the property source, such as the parent dataset for inherited values.",
    )


@model(update=True, unknown="keep")
class PoolDatasetEntryUserProperties:
    comments: PoolDatasetEntryProperty = Field(
        description="ZFS comments property for storing descriptive text about the dataset.",
    )
    quota_warning: PoolDatasetEntryProperty = Field(description="ZFS quota warning threshold property as a percentage.")
    quota_critical: PoolDatasetEntryProperty = Field(
        description="ZFS quota critical threshold property as a percentage.",
    )
    refquota_warning: PoolDatasetEntryProperty = Field(
        description="ZFS reference quota warning threshold property as a percentage.",
    )
    refquota_critical: PoolDatasetEntryProperty = Field(
        description="ZFS reference quota critical threshold property as a percentage.",
    )
    managedby: PoolDatasetEntryProperty = Field(description="Identifies which service or system manages this dataset.")


@model(update=True, unknown="keep")
class PoolDatasetEntry:
    id: str = Field(examples=["tank/dataset/child"], description="The full dataset path including pool name.")
    type: str = Field(examples=["FILESYSTEM", "VOLUME"], description="The dataset type.")
    name: str = Field(description="The dataset name without the pool prefix.")
    pool: str = Field(description="The name of the ZFS pool containing this dataset.")
    encrypted: bool = Field(description="Whether the dataset is encrypted.")
    encryption_root: str | None = Field(
        description="The root dataset where encryption is enabled. `null` if the dataset is not encrypted.",
    )
    key_loaded: bool | None = Field(
        description=(
            "Whether the encryption key is currently loaded for encrypted datasets. `null` for unencrypted datasets."
        ),
    )
    children: list = Field(description="Array of child dataset objects nested under this dataset.")
    user_properties: PoolDatasetEntryUserProperties = Field(
        description="Custom user-defined ZFS properties set on this dataset as key-value pairs.",
    )
    locked: bool = Field(description="Whether an encrypted dataset is currently locked (key not loaded).")
    tier: TierInfo | None = Field(
        description=(
            "Performance tier. `null` if tiering disabled, if underlying pool does not support tiering, or if "
            "deduplication is enabled on the dataset."
        ),
    )
    deduplication: PoolDatasetEntryProperty = Field(
        description="ZFS deduplication setting - whether identical data blocks are stored only once.",
    )
    aclmode: PoolDatasetEntryProperty = Field(
        description="How Access Control Lists (ACLs) are handled when chmod is used.",
    )
    acltype: PoolDatasetEntryProperty = Field(
        description="The type of Access Control List system used (NFSV4, POSIX, or OFF).",
    )
    xattr: PoolDatasetEntryProperty = Field(description="Extended attributes storage method (on/off).")
    atime: PoolDatasetEntryProperty = Field(
        description="Whether file access times are updated when files are accessed.",
    )
    casesensitivity: PoolDatasetEntryProperty = Field(
        description="File name case sensitivity setting (sensitive/insensitive).",
    )
    checksum: PoolDatasetEntryProperty = Field(description="Data integrity checksum algorithm used for this dataset.")
    exec: PoolDatasetEntryProperty = Field(description="Whether files in this dataset can be executed.")
    sync: PoolDatasetEntryProperty = Field(description="Synchronous write behavior (standard/always/disabled).")
    compression: PoolDatasetEntryProperty = Field(
        description="Compression algorithm and level applied to data in this dataset.",
    )
    compressratio: PoolDatasetEntryProperty = Field(
        description="The achieved compression ratio as a decimal (e.g., '2.50x').",
    )
    origin: PoolDatasetEntryProperty = Field(
        description="The snapshot from which this clone was created. Empty for non-clone datasets.",
    )
    quota: PoolDatasetEntryProperty = Field(
        description="Maximum amount of disk space this dataset and its children can consume.",
    )
    refquota: PoolDatasetEntryProperty = Field(
        description="Maximum amount of disk space this dataset itself can consume (excluding children).",
    )
    reservation: PoolDatasetEntryProperty = Field(
        description="Minimum amount of disk space guaranteed to be available to this dataset and its children.",
    )
    refreservation: PoolDatasetEntryProperty = Field(
        description="Minimum amount of disk space guaranteed to be available to this dataset itself.",
    )
    copies: PoolDatasetEntryProperty = Field(
        description="Number of copies of data blocks to maintain for redundancy (1-3).",
    )
    snapdir: PoolDatasetEntryProperty = Field(description="Visibility of the .zfs/snapshot directory (visible/hidden).")
    readonly: PoolDatasetEntryProperty = Field(description="Whether the dataset is read-only.")
    recordsize: PoolDatasetEntryProperty = Field(
        description="The suggested block size for files in this filesystem dataset.",
    )
    sparse: PoolDatasetEntryProperty = Field(description="For volumes, whether to use sparse (thin) provisioning.")
    volsize: PoolDatasetEntryProperty = Field(description="For volumes, the logical size of the volume.")
    volblocksize: PoolDatasetEntryProperty = Field(description="For volumes, the block size used by the volume.")
    key_format: PoolDatasetEntryProperty = Field(
        description="Format of the encryption key (hex/raw/passphrase). Only relevant for encrypted datasets.",
    )
    encryption_algorithm: PoolDatasetEntryProperty = Field(
        description="Encryption algorithm used (e.g., AES-256-GCM). Only relevant for encrypted datasets.",
    )
    used: PoolDatasetEntryProperty = Field(
        description="Total amount of disk space consumed by this dataset and all its children.",
    )
    usedbychildren: PoolDatasetEntryProperty = Field(description="Amount of disk space consumed by child datasets.")
    usedbydataset: PoolDatasetEntryProperty = Field(
        description="Amount of disk space consumed by this dataset itself, excluding children and snapshots.",
    )
    usedbyrefreservation: PoolDatasetEntryProperty = Field(
        description="Amount of disk space consumed by the refreservation of this dataset.",
    )
    usedbysnapshots: PoolDatasetEntryProperty = Field(
        description="Amount of disk space consumed by snapshots of this dataset.",
    )
    available: PoolDatasetEntryProperty = Field(
        description="Amount of disk space available to this dataset and its children.",
    )
    special_small_block_size: PoolDatasetEntryProperty = Field(
        description="Size threshold below which blocks are stored on special vdevs if configured.",
    )
    pbkdf2iters: PoolDatasetEntryProperty = Field(
        description="Number of PBKDF2 iterations used for passphrase-based encryption keys.",
    )
    creation: PoolDatasetEntryProperty = Field(description="Timestamp when this dataset was created.")
    snapdev: PoolDatasetEntryProperty = Field(
        description="Controls visibility of volume snapshots under /dev/zvol/<pool>/.",
    )
    mountpoint: str | None = Field(
        description="Filesystem path where this dataset is mounted. Null for unmounted datasets or volumes.",
    )


@model
class PoolDatasetChangeKeyOptions:
    generate_key: bool = Field(
        default=False,
        description="Generate a new random encryption key instead of using a provided key or passphrase.",
    )
    key_file: bool = Field(
        default=False,
        description="Whether the provided key is from a key file rather than entered directly.",
    )
    pbkdf2iters: int = Field(
        default=1300000,
        ge=1300000,
        description=(
            "Number of PBKDF2 iterations for passphrase-based keys. Higher values improve security against brute force "
            "attacks but increase unlock time."
        ),
    )
    passphrase: Secret[NonEmptyString | None] = Field(
        default=None,
        description="Passphrase to use for encryption key derivation.",
    )
    key: Secret[Annotated[str, Limits(min_length=64, max_length=64)] | None] = Field(
        default=None,
        description="Raw hex-encoded encryption key.",
    )


@model
class PoolDatasetCreateUserProperty:
    key: str = Field(
        examples=["custom:backup_policy", "org:created_by"],
        pattern=".*:.*",
        description="User property key in namespace:property format.",
    )
    value: Multiline[str] = Field(description="The value to assign to the user property.")


@model
class PoolDatasetCreate:
    name: DATASET_NAME = Field(description="The name of the dataset to create.")
    comments: Multiline[str] = Field(default="INHERIT", description="Comments or description for the dataset.")
    sync: Literal["STANDARD", "ALWAYS", "DISABLED", "INHERIT"] = Field(
        default="INHERIT",
        description="Synchronous write behavior for the dataset.",
    )
    snapdev: Literal["HIDDEN", "VISIBLE", "INHERIT"] = Field(
        default=NotRequired,
        description="Controls visibility of volume snapshots under /dev/zvol/.",
    )
    compression: Literal[
        "ON",
        "OFF",
        "LZ4",
        "GZIP",
        "GZIP-1",
        "GZIP-2",
        "GZIP-3",
        "GZIP-4",
        "GZIP-5",
        "GZIP-6",
        "GZIP-7",
        "GZIP-8",
        "GZIP-9",
        "ZSTD",
        "ZSTD-FAST",
        "ZLE",
        "LZJB",
        "ZSTD-1",
        "ZSTD-2",
        "ZSTD-3",
        "ZSTD-4",
        "ZSTD-5",
        "ZSTD-6",
        "ZSTD-7",
        "ZSTD-8",
        "ZSTD-9",
        "ZSTD-10",
        "ZSTD-11",
        "ZSTD-12",
        "ZSTD-13",
        "ZSTD-14",
        "ZSTD-15",
        "ZSTD-16",
        "ZSTD-17",
        "ZSTD-18",
        "ZSTD-19",
        "ZSTD-FAST-1",
        "ZSTD-FAST-2",
        "ZSTD-FAST-3",
        "ZSTD-FAST-4",
        "ZSTD-FAST-5",
        "ZSTD-FAST-6",
        "ZSTD-FAST-7",
        "ZSTD-FAST-8",
        "ZSTD-FAST-9",
        "ZSTD-FAST-10",
        "ZSTD-FAST-20",
        "ZSTD-FAST-30",
        "ZSTD-FAST-40",
        "ZSTD-FAST-50",
        "ZSTD-FAST-60",
        "ZSTD-FAST-70",
        "ZSTD-FAST-80",
        "ZSTD-FAST-90",
        "ZSTD-FAST-100",
        "ZSTD-FAST-500",
        "ZSTD-FAST-1000",
        "INHERIT",
    ] = Field(
        default="INHERIT",
        description=(
            "Compression algorithm to use for the dataset. Higher numbered variants provide better compression but use "
            "more CPU. 'INHERIT' uses the parent dataset's setting."
        ),
    )
    exec: Literal["ON", "OFF", "INHERIT"] = Field(
        default="INHERIT",
        description="Whether files in this dataset can be executed.",
    )
    managedby: NonEmptyString = Field(
        default="INHERIT",
        description="Identifies which service or system manages this dataset.",
    )
    quota_warning: Annotated[int, Limits(ge=0, le=100)] | Literal["INHERIT"] = Field(
        default="INHERIT",
        description="Percentage of dataset quota at which to issue a warning. 0-100 or 'INHERIT'.",
    )
    quota_critical: Annotated[int, Limits(ge=0, le=100)] | Literal["INHERIT"] = Field(
        default="INHERIT",
        description="Percentage of dataset quota at which to issue a critical alert. 0-100 or 'INHERIT'.",
    )
    refquota_warning: Annotated[int, Limits(ge=0, le=100)] | Literal["INHERIT"] = Field(
        default="INHERIT",
        description="Percentage of reference quota at which to issue a warning. 0-100 or 'INHERIT'.",
    )
    refquota_critical: Annotated[int, Limits(ge=0, le=100)] | Literal["INHERIT"] = Field(
        default="INHERIT",
        description="Percentage of reference quota at which to issue a critical alert. 0-100 or 'INHERIT'.",
    )
    reservation: int = Field(
        default=NotRequired,
        description="Minimum disk space guaranteed to this dataset and its children in bytes.",
    )
    refreservation: int = Field(
        default=NotRequired,
        description="Minimum disk space guaranteed to this dataset itself in bytes.",
    )
    special_small_block_size: int | Literal["INHERIT"] = Field(
        default=NotRequired,
        description="Size threshold below which blocks are stored on special vdevs in bytes.",
    )
    copies: int | Literal["INHERIT"] = Field(
        default="INHERIT",
        description="Number of copies of data blocks to maintain for redundancy.",
    )
    snapdir: Literal["DISABLED", "VISIBLE", "HIDDEN", "INHERIT"] = Field(
        default="INHERIT",
        description=(
            "Controls visibility of the `.zfs/snapshot` directory. 'DISABLED' hides snapshots, 'VISIBLE' shows them, "
            "'HIDDEN' makes them accessible but not listed."
        ),
    )
    deduplication: Literal["ON", "VERIFY", "OFF", "INHERIT"] = Field(
        default="INHERIT",
        description=(
            "Deduplication setting. 'ON' enables dedup, 'VERIFY' enables with checksum verification, 'OFF' disables."
            " While ZFS tiering is enabled, cannot be enabled on a dataset in the PERFORMANCE tier (data on the"
            " SPECIAL vdev) or on one with a PERFORMANCE-tier descendant that would inherit the setting."
        ),
    )
    checksum: Literal[
        "ON", "OFF", "FLETCHER2", "FLETCHER4", "SHA256", "SHA512", "SKEIN", "EDONR", "BLAKE3", "INHERIT"
    ] = Field(
        default="INHERIT",
        description=(
            "Checksum algorithm to verify data integrity. Higher security algorithms like SHA256 provide better "
            "protection but use more CPU."
        ),
    )
    readonly: Literal["ON", "OFF", "INHERIT"] = Field(
        default="INHERIT",
        description="Whether the dataset is read-only.",
    )
    share_type: Literal["GENERIC", "MULTIPROTOCOL", "NFS", "SMB", "APPS"] = Field(
        default="GENERIC",
        description="Optimization type for the dataset based on its intended use.",
    )
    encryption_options: PoolCreateEncryptionOptions = Field(
        default_factory=PoolCreateEncryptionOptions,
        description="Configuration for encryption of dataset for `name` pool.",
    )
    encryption: bool = Field(
        default=False,
        description=(
            "Create a ZFS encrypted root dataset for `name` pool.\n"
            "There is 1 case where ZFS encryption is not allowed for a dataset:\n"
            "1) If the parent dataset is encrypted with a passphrase and `name` is being created with a key for "
            "encrypting the dataset."
        ),
    )
    inherit_encryption: bool = Field(
        default=True,
        description="Whether to inherit encryption settings from the parent dataset.",
    )
    user_properties: list[PoolDatasetCreateUserProperty] = Field(
        default=[],
        description="Custom user-defined properties to set on the dataset.",
    )
    create_ancestors: bool = Field(default=False, description="Whether to create any missing parent datasets.")


@model
class PoolDatasetCreateFilesystem(PoolDatasetCreate):
    type: Literal["FILESYSTEM"] = Field(default="FILESYSTEM", description="Type of dataset to create - filesystem.")
    aclmode: Literal["PASSTHROUGH", "RESTRICTED", "DISCARD", "INHERIT"] = Field(
        default=NotRequired,
        description="How Access Control Lists are handled when chmod is used.",
    )
    acltype: Literal["OFF", "NFSV4", "POSIX", "INHERIT"] = Field(
        default=NotRequired,
        description="The type of Access Control List system to use.",
    )
    atime: Literal["ON", "OFF", "INHERIT"] = Field(
        default=NotRequired,
        description="Whether file access times are updated when files are accessed.",
    )
    casesensitivity: Literal["SENSITIVE", "INSENSITIVE", "INHERIT"] = Field(
        default=NotRequired,
        description="File name case sensitivity setting.",
    )
    quota: Annotated[int, Limits(ge=1024**3)] | Literal[0, None] = Field(
        default=NotRequired,
        description="Maximum disk space this dataset and its children can consume in bytes.",
    )
    refquota: Annotated[int, Limits(ge=1024**3)] | Literal[0, None] = Field(
        default=NotRequired,
        description="Maximum disk space this dataset itself can consume in bytes.",
    )
    recordsize: str = Field(
        default=NotRequired,
        description="The suggested block size for files in this filesystem dataset.",
    )


@model
class PoolDatasetCreateVolume(PoolDatasetCreate):
    type: Literal["VOLUME"] = Field(default="VOLUME", description="Type of dataset to create - volume (zvol).")
    force_size: bool = Field(default=NotRequired, description="Force creation even if the size is not optimal.")
    sparse: bool = Field(default=NotRequired, description="Whether to use sparse (thin) provisioning for the volume.")
    volsize: int = Field(description="The volume size in bytes; supposed to be a multiple of the block size.")
    volblocksize: Literal["512", "512B", "1K", "2K", "4K", "8K", "16K", "32K", "64K", "128K"] = Field(
        default=NotRequired,
        description="Defaults to `128K` if the parent pool is a DRAID pool or `16K` otherwise.",
    )


@model
class PoolDatasetDeleteOptions:
    recursive: bool = Field(
        default=False,
        description=(
            "Also delete/destroy all children datasets. When root dataset is specified as `id` with `recursive`, it "
            "will destroy all the children of the root dataset present leaving root dataset intact."
        ),
    )
    force: bool = Field(default=False, description="Delete datasets even if they are busy.")


@model
class PoolDatasetEncryptionSummaryOptionsDataset:
    force: bool = Field(
        default=False,
        description="Force unlock even if the mount path already exists and is not empty.",
    )
    name: NonEmptyString = Field(description="The dataset name to unlock.")
    key: Secret[Annotated[str, Limits(min_length=64, max_length=64)]] = Field(
        default=NotRequired,
        description="Raw hex-encoded encryption key for this dataset.",
    )
    passphrase: Secret[NonEmptyString] = Field(
        default=NotRequired,
        description="Passphrase for this dataset if using passphrase-based encryption.",
    )


@model
class PoolDatasetEncryptionSummaryOptions:
    key_file: bool = Field(default=False, description="Whether keys are provided via key files rather than directly.")
    force: bool = Field(default=False, description="Force unlock operations even if mount paths already exist.")
    datasets: list[PoolDatasetEncryptionSummaryOptionsDataset] = Field(
        default=[],
        description="Array of dataset-specific unlock options and credentials.",
    )


@model
class PoolDatasetEncryptionSummary:
    """
    There are 2 keys which show if a recursive unlock operation is done for `id`, which dataset will be unlocked and \
    if not why it won't be unlocked. The keys namely are `unlock_successful` and `unlock_error`. The former is a \
    boolean value showing if unlock would succeed/fail. The latter is description why it failed if it failed.

    In some cases it's possible that the provided key/passphrase is valid but the path where the dataset is supposed \
    to be mounted after being unlocked already exists and is not empty. In this case, unlock operation would fail and \
    `unlock_error` will reflect this error appropriately. This can be overridden by setting \
    `options.datasets.X.force` boolean flag or by setting `options.force` flag. In practice, when the dataset is \
    going to be unlocked and these flags have been provided to `pool.dataset.unlock`, system will rename the \
    directory/file path where the dataset should be mounted resulting in successful unlock of the dataset.

    If a dataset is already unlocked, it will show up as true for "unlock_successful" regardless of what key user \
    provided as the unlock keys in the output are to reflect what a real unlock operation would behave. If user is \
    interested in seeing if a provided key is valid or not, then the key to look out for in the output is "valid_key" \
    which based on what system has in database or if a user provided one, validates the key and sets a boolean value \
    for the dataset.
    """

    name: str = Field(description="The dataset name.")
    key_format: str = Field(description="The format of the encryption key (hex, raw, or passphrase).")
    key_present_in_database: bool = Field(
        description="Whether an encryption key for this dataset exists in the system database.",
    )
    valid_key: bool = Field(description="Whether the provided key is valid for this dataset.")
    locked: bool = Field(description="Whether the dataset is currently locked.")
    unlock_error: Multiline[str] | None = Field(
        description="Error message if unlock would fail, or `null` if unlock would succeed.",
    )
    unlock_successful: bool = Field(description="Whether an unlock operation would be successful.")


@model
class PoolDatasetLockOptions:
    force_umount: bool = Field(default=False, description="Force unmounting of the dataset before locking.")


@model(update=True)
class _PoolDatasetQuota:
    used_bytes: int = Field(
        description=(
            "The number of bytes the user has written to the dataset. A value of zero means unlimited. May not "
            "instantly update as space is used."
        ),
    )
    quota: int = Field(description="The quota size in bytes. Absent if no quota is set.")


@model(update=True)
class PoolDatasetUserGroupQuota(_PoolDatasetQuota):
    quota_type: Literal["USER", "GROUP"] = Field(description="Type identifier for user or group quotas.")
    id: int = Field(description="The UID or GID to which the quota applies.")
    name: str | None = Field(
        description=(
            "The user or group name to which the quota applies. Value is null if the id in the quota cannot be resolved"
            " to a user or group. This indicates that the user or group does not exist on the server."
        ),
    )
    obj_used: int = Field(description="The number of objects currently owned by `id`.")
    obj_quota: int = Field(
        description=(
            "The number of objects that may be owned by `id`. A value of zero means unlimited. Absent if no objquota is"
            " set."
        ),
    )


@model(update=True)
class PoolDatasetDatasetQuota(_PoolDatasetQuota):
    quota_type: Literal["DATASET"] = Field(description="Type identifier for dataset quotas.")
    id: str = Field(description="Name of the dataset.")
    name: str = Field(description="Name of the dataset.")
    refquota: int = Field(description="The dataset's reference quota in bytes.")


@model(update=True)
class PoolDatasetProjectQuota(_PoolDatasetQuota):
    quota_type: Literal["PROJECT"] = Field(description="Type identifier for project quotas.")
    id: int = Field(description="The project ID.")
    obj_used: int = Field(description="The number of objects currently owned by `id`.")
    obj_quota: int = Field(
        description=(
            "The number of objects that may be owned by `id`. A value of zero means unlimited. Absent if no objquota is"
            " set."
        ),
    )


PoolDatasetQuota = Annotated[
    PoolDatasetUserGroupQuota | PoolDatasetDatasetQuota | PoolDatasetProjectQuota, OneOf("quota_type")
]


@model
class PoolDatasetSetQuota:
    quota_type: Literal["DATASET", "USER", "USEROBJ", "GROUP", "GROUPOBJ"] = Field(
        description=(
            "The type of quota to apply to the dataset. There are three over-arching types of quotas for ZFS datasets:"
            "\n"
            "\n"
            "* **Dataset quotas and refquotas.** If a `DATASET` quota type is specified in this API call, then the API "
            "acts as a wrapper for `pool.dataset.update`.\n"
            "* **User and group quotas.** These limit the amount of disk space consumed by files that are owned by the "
            'specified users or groups. If the respective "object quota" type is specfied, then the quota limits the '
            "number of objects that may be owned by the specified user or group.\n"
            "* **Project quotas.** These limit the amount of disk space consumed by files that are owned by the "
            "specified project. *Project quotas are not yet implemented.*"
        ),
    )
    id: str = Field(
        description=(
            "The UID, GID, or name to which the quota applies. If `quota_type` is 'DATASET', then `id` must be either "
            "`QUOTA` or `REFQUOTA`."
        ),
    )
    quota_value: int | None = Field(
        description="The quota size in bytes. Setting a value of `0` removes the user or group quota.",
    )


@model
class PoolDatasetUnlockOptionsDataset(PoolDatasetEncryptionSummaryOptionsDataset):
    recursive: bool = Field(default=False, description="Apply the key or passphrase to all encrypted children.")


@model
class PoolDatasetUnlockOptions:
    force: bool = Field(
        default=False,
        description=(
            "In some cases it's possible that the provided key/passphrase is valid but the path where the dataset is "
            "supposed to be mounted after being unlocked already exists and is not empty. In this case, unlock "
            "operation would fail. This can be overridden by setting `datasets.X.force` boolean flag or by setting "
            "`force` flag. When any of these flags are set, system will rename the existing directory/file path where "
            "the dataset should be mounted resulting in successful unlock of the dataset."
        ),
    )
    key_file: bool = Field(
        default=False,
        description="Whether to use a key file instead of a passphrase for unlocking encrypted datasets.",
    )
    recursive: bool = Field(default=False, description="Whether to recursively unlock child datasets.")
    toggle_attachments: bool = Field(
        default=True,
        description=(
            "Whether attachments should be put in action after unlocking the dataset(s). Toggling attachments can "
            "theoretically lead to service interruption when daemons configurations are reloaded (this should not "
            "happen, and if this happens it should be considered a bug). As TrueNAS does not have a state for resources"
            " that should be unlocked but are still locked, disabling this option will put the system into an "
            "inconsistent state so it should really never be disabled."
        ),
    )
    datasets: list[PoolDatasetUnlockOptionsDataset] = Field(
        default=[],
        description="List of specific datasets with their individual unlock options.",
    )


@model
class PoolDatasetUnlock:
    unlocked: list[str] = Field(description="Array of dataset names that were successfully unlocked.")
    failed: dict = Field(
        description="Object containing datasets that failed to unlock and their respective error messages.",
    )


@model
class PoolDatasetUpdateUserProperty(PoolDatasetCreateUserProperty):
    value: Multiline[str] = Field(
        default=NotRequired,
        description="New value for the user property. Not required if removing the property.",
    )
    remove: bool = Field(default=NotRequired, description="Whether to remove this user property from the dataset.")


@model(
    update=True,
    omit=(
        "name",
        "type",
        "casesensitivity",
        "share_type",
        "sparse",
        "volblocksize",
        "encryption",
        "encryption_options",
        "inherit_encryption",
    ),
)
class PoolDatasetUpdate(PoolDatasetCreateFilesystem, PoolDatasetCreateVolume):
    user_properties_update: list[PoolDatasetUpdateUserProperty] = Field(
        description="Array of user property updates to apply to the dataset.",
    )


# --------------------   Args and Results   ------------------------ #


@model
class PoolDatasetAttachmentsArgs:
    id: str = Field(description="The dataset ID (full path) to retrieve attachments for.")


@model
class PoolDatasetAttachmentsResult:
    result: list[PoolAttachment] = Field(description="Array of services and resources attached to the dataset.")


@model
class PoolDatasetChangeKeyArgs:
    id: str = Field(description="The dataset ID (full path) to change the encryption key for.")
    options: PoolDatasetChangeKeyOptions = Field(
        default_factory=PoolDatasetChangeKeyOptions,
        description="Configuration options for changing the encryption key.",
    )


@model
class PoolDatasetChangeKeyResult:
    result: None = Field(description="Returns `null` on successful key change.")


@model
class PoolDatasetChecksumChoicesArgs:
    pass


@single_argument_result
@model
class PoolDatasetChecksumChoicesResult:
    ON: Literal["ON"]
    OFF: Literal["OFF"]
    FLETCHER2: Literal["FLETCHER2"]
    FLETCHER4: Literal["FLETCHER4"]
    SHA256: Literal["SHA256"]
    SHA512: Literal["SHA512"]
    SKEIN: Literal["SKEIN"]
    EDONR: Literal["EDONR"]
    BLAKE3: Literal["BLAKE3"]


@model
class PoolDatasetCompressionChoicesArgs:
    pass


@model
class PoolDatasetCompressionChoicesResult:
    result: dict[str, str] = Field(description="Object mapping compression algorithm names to their descriptions.")


@model
class PoolDatasetCreateArgs:
    data: PoolDatasetCreateFilesystem | PoolDatasetCreateVolume = Field(
        discriminator="type",
        description="Configuration data for creating a new ZFS dataset.",
    )

    @classmethod
    def prepare(cls, data: dict[str, Any]) -> dict[str, Any]:
        """Default to FILESYSTEM type if not specified (backward compatibility)"""
        if "data" in data:
            if isinstance(data["data"], dict) and "type" not in data["data"]:
                data["data"]["type"] = "FILESYSTEM"
        return data


@model
class PoolDatasetCreateResult:
    result: PoolDatasetEntry = Field(description="The newly created dataset information.")


@model
class PoolDatasetDeleteArgs:
    id: str = Field(description="The dataset ID (full path) to delete.")
    options: PoolDatasetDeleteOptions = Field(
        default_factory=PoolDatasetDeleteOptions,
        description="Options controlling the deletion behavior such as recursive and force flags.",
    )


@model
class PoolDatasetDeleteResult:
    result: Literal[None, True] = Field(
        description=(
            'Return true on successful deletion or null if the `zfs destroy` command fails with "dataset does not '
            'exist".'
        ),
    )


@model
class PoolDatasetDetailsArgs:
    """Get detailed information about all datasets."""

    pass


@model
class PoolDatasetDetailsResult:
    result: list[dict] = Field(description="Array of detailed dataset information objects.")


@model
class PoolDatasetEncryptionSummaryArgs:
    id: str = Field(description="The dataset ID (full path) to generate an encryption summary for.")
    options: PoolDatasetEncryptionSummaryOptions = Field(
        default_factory=PoolDatasetEncryptionSummaryOptions,
        description="Options for generating the encryption summary including force settings and datasets.",
    )


@model
class PoolDatasetEncryptionSummaryResult:
    result: list[PoolDatasetEncryptionSummary] = Field(
        description=(
            "Array of encryption status information for datasets that would be affected by an unlock operation."
        ),
    )


@model
class PoolDatasetExportKeyArgs:
    id: str = Field(description="The dataset ID (full path) to export the encryption key from.")
    download: bool = Field(default=False, description="Whether to prepare the key for download as a file.")


@model
class PoolDatasetExportKeyResult:
    result: Secret[str | None] = Field(
        description="The exported encryption key as a hex string, or `null` if no key is available.",
    )


@model
class PoolDatasetExportKeysArgs:
    id: str = Field(description="The dataset ID (full path) to export keys from recursively.")


@model
class PoolDatasetExportKeysResult:
    result: None = Field(description="Returns `null` on successful key export.")


@model
class PoolDatasetExportKeysForReplicationArgs:
    id: int = Field(description="The pool ID to export dataset keys for replication purposes.")


@model
class PoolDatasetExportKeysForReplicationResult:
    result: None


@model
class PoolDatasetGetQuotaArgs:
    dataset: str = Field(description="The dataset path to retrieve quotas for.")
    quota_type: Literal["USER", "GROUP", "DATASET", "PROJECT"] = Field(description="The type of quotas to retrieve.")
    filters: QueryFilters = Field(default=[], description="Query filters to limit the results returned.")
    options: QueryOptions = Field(default=QueryOptions(), description="Query options such as sorting and pagination.")


@model
class PoolDatasetGetQuotaResult:
    result: list[PoolDatasetQuota] | PoolDatasetQuota | int = Field(
        description="Array of quota information for the specified quota type.",
    )


@model
class PoolDatasetInheritParentEncryptionPropertiesArgs:
    id: str = Field(description="The dataset ID (full path) to inherit encryption properties from its parent.")


@model
class PoolDatasetInheritParentEncryptionPropertiesResult:
    result: None = Field(description="Returns `null` on successful inheritance of parent encryption properties.")


@single_argument_args("data")
@model
class PoolDatasetInsertOrUpdateEncryptedRecordArgs:
    encryption_key: Any = Field(default=None, description="The encryption key data to insert or update.")
    id: int | None = Field(default=None, description="The record ID for updates, or null for new records.")
    name: NonEmptyString = Field(description="The dataset name for the encryption record.")
    key_format: str | None = Field(
        examples=["hex", "raw", "passphrase"],
        description="The format of the encryption key.",
    )


@model
class PoolDatasetInsertOrUpdateEncryptedRecordResult:
    result: int | None = Field(description="Returns inserted or updated record ID, or `null` otherwise.")


@model
class PoolDatasetLockArgs:
    id: str = Field(description="The dataset ID (full path) to lock.")
    options: PoolDatasetLockOptions = Field(
        default_factory=PoolDatasetLockOptions,
        description="Options for locking the dataset, such as force unmount settings.",
    )


@model
class PoolDatasetLockResult:
    result: Literal[True] = Field(description="Dataset is locked.")


@model
class PoolDatasetProcessesArgs:
    id: str = Field(description="The dataset ID (full path) to list processes for.")


@model
class PoolDatasetProcessesResult:
    result: list[PoolProcess] = Field(description="Array of processes currently using the dataset.")


@model
class PoolDatasetPromoteArgs:
    id: str = Field(description="The clone dataset ID (full path) to promote to become the parent.")


@model
class PoolDatasetPromoteResult:
    result: None = Field(description="Returns `null` on successful clone promotion.")


@model
class PoolDatasetRecommendedZvolBlocksizeArgs:
    pool: str = Field(description="The pool name to get the recommended volume block size for.")


@model
class PoolDatasetRecommendedZvolBlocksizeResult:
    result: str = Field(description="The recommended block size for volumes on this pool.")


@model
class PoolDatasetRecordsizeChoicesArgs:
    pool_name: str | None = Field(
        default=None,
        description="Optional pool name to get record size choices for. If not provided, returns general choices.",
    )


@model
class PoolDatasetRecordsizeChoicesResult:
    result: list[str] = Field(description="Array of available record size options for filesystem datasets.")


@model
class PoolDatasetSetQuotaArgs:
    dataset: str = Field(description="The name of the target ZFS dataset.")
    quotas: list[PoolDatasetSetQuota] = Field(
        max_length=100,
        default=[PoolDatasetSetQuota(quota_type="USER", id="0", quota_value=0)],
        description=(
            "Specify an array of quota entries to apply to dataset. The array may contain all supported quota types."
        ),
    )


@model
class PoolDatasetSetQuotaResult:
    result: None = Field(description="Returns `null` on successful quota update.")


@model
class PoolDatasetUnlockArgs:
    id: str = Field(description="The dataset ID (full path) to unlock.")
    options: PoolDatasetUnlockOptions = Field(
        default_factory=PoolDatasetUnlockOptions,
        description="Options for unlocking including force settings, recursion, and dataset-specific keys.",
    )


@model
class PoolDatasetUnlockResult:
    result: PoolDatasetUnlock = Field(
        description="Results of the unlock operation including successful and failed datasets.",
    )


@model
class PoolDatasetDestroySnapshotsArgs:
    name: str = Field(description="The dataset name to destroy snapshots for.")
    snapshots: "PoolDatasetDestroySnapshotsArgsSnapshots" = Field(
        description="Specification of which snapshots to destroy (all, specific ones, or ranges).",
    )


@model
class PoolDatasetDestroySnapshotsArgsSnapshots:
    all: bool = Field(default=False, description="Whether to destroy all snapshots for the dataset.")
    recursive: bool = Field(default=False, description="Whether to recursively destroy snapshots of child datasets.")
    snapshots: list[Union["PoolDatasetDestroySnapshotsArgsSnapshotSpec", str]] = Field(
        default=[],
        description="Array of specific snapshot names or snapshot range specifications to destroy.",
    )


@model
class PoolDatasetDestroySnapshotsArgsSnapshotSpec:
    start: str | None = Field(
        default=None,
        description="Starting snapshot name for the range. Null to start from the beginning.",
    )
    end: str | None = Field(
        default=None,
        description="Ending snapshot name for the range. Null to continue to the end.",
    )


@model
class PoolDatasetDestroySnapshotsResult:
    result: list[str] = Field(description="Array of snapshot names that were successfully destroyed.")


@model
class PoolDatasetUpdateArgs:
    id: str = Field(description="The dataset ID (full path) to update.")
    data: PoolDatasetUpdate = Field(description="The dataset properties to update.")


@model
class PoolDatasetUpdateResult:
    result: PoolDatasetEntry = Field(description="The updated dataset information.")


@model
class PoolDatasetRenameOptions:
    new_name: DATASET_NAME = Field(description="The new name for the dataset.")
    recursive: bool = Field(default=False, description="Whether to recursively rename snapshots.")
    force: bool = Field(
        default=False,
        description=(
            "This operation does not check whether the dataset is currently in use. Renaming an active dataset may "
            "disrupt SMB shares, iSCSI targets, snapshots, replication, and other services.\n"
            "\n"
            "Set Force only if you understand and accept the risks."
        ),
    )


@model
class PoolDatasetRenameArgs:
    id: NonEmptyString = Field(description="The current dataset ID (full path) to rename.")
    data: PoolDatasetRenameOptions = Field(
        description="The rename operation options including the new name and safety flags.",
    )


@model
class PoolDatasetRenameResult:
    result: None = Field(description="Returns `null` on successful dataset rename.")
