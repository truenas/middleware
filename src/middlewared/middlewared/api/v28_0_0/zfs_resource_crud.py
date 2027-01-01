from typing import Annotated, Literal

from pydantic import Field, Secret

from middlewared.api.base import (
    BaseModel,
    Excluded,
    Multiline,
    NonEmptyString,
    NotRequired,
    Private,
    UniqueList,
    ZFSSize,
    ZFSSpaceLimit,
    excluded_field,
)

from .pool import PoolAttachment, PoolProcess
from .pool_dataset import DATASET_NAME
from .zfs_tier import TierInfo

__all__ = (
    "ZFSResourceEntry",
    "ZFSResourceCreateArgsData",
    "ZFSResourceCreateArgs",
    "ZFSResourceCreateEncryption",
    "ZFSResourceCreateProperties",
    "ZFSResourceCreateResult",
    "ZFSResourceAttachmentsArgs",
    "ZFSResourceAttachmentsResult",
    "ZFSResourceChecksum",
    "ZFSResourceChecksumChoicesArgs",
    "ZFSResourceChecksumChoicesResult",
    "ZFSResourceCompression",
    "ZFSResourceCompressionChoicesArgs",
    "ZFSResourceCompressionChoicesResult",
    "ZFSResourceDestroyArgsData",
    "ZFSResourceDestroyArgs",
    "ZFSResourceDestroyResult",
    "ZFSResourceListAddedEvent",
    "ZFSResourceListArgs",
    "ZFSResourceListChangedEvent",
    "ZFSResourceListRemovedEvent",
    "ZFSResourceListResult",
    "ZFSResourceProcessesArgs",
    "ZFSResourceProcessesResult",
    "ZFSResourcePromoteArgsData",
    "ZFSResourcePromoteArgs",
    "ZFSResourcePromoteResult",
    "ZFSResourceRecommendedZvolBlocksizeArgs",
    "ZFSResourceRecommendedZvolBlocksizeResult",
    "ZFSResourceRecordsizeChoicesArgs",
    "ZFSResourceRecordsizeChoicesResult",
    "ZFSResourceRenameArgsData",
    "ZFSResourceRenameArgs",
    "ZFSResourceRenameResult",
    "ZFSResourceQuery",
    "ZFSResourceQueryArgs",
    "ZFSResourceQueryResult",
    "ZFSResourceSetArgsData",
    "ZFSResourceSetArgs",
    "ZFSResourceSetChange",
    "ZFSResourceSetProperties",
    "ZFSResourceSetResult",
    "ZFSResourceShareType",
    "ZFSResourceShareTypeChoicesArgs",
    "ZFSResourceShareTypeChoicesResult",
)

PROP_SRC = Literal["NONE", "DEFAULT", "TEMPORARY", "LOCAL", "INHERITED", "RECEIVED"]

ON_OFF = Literal["off", "on"]
CACHE = Literal["none", "metadata", "all"]
ACLINHERIT = Literal["discard", "noallow", "restricted", "passthrough", "passthrough-x"]
ACLMODE = Literal["discard", "groupmask", "passthrough", "restricted"]
ACLTYPE = Literal["off", "posix", "nfsv4"]
CASESENSITIVITY = Literal["sensitive", "insensitive", "mixed"]
ZFSResourceChecksum = Literal["on", "off", "fletcher2", "fletcher4", "sha256", "sha512", "skein", "edonr", "blake3"]
ZFSResourceCompression = Literal[
    "on",
    "off",
    "lzjb",
    "gzip",
    "gzip-1",
    "gzip-2",
    "gzip-3",
    "gzip-4",
    "gzip-5",
    "gzip-6",
    "gzip-7",
    "gzip-8",
    "gzip-9",
    "zle",
    "lz4",
    "zstd",
    "zstd-1",
    "zstd-2",
    "zstd-3",
    "zstd-4",
    "zstd-5",
    "zstd-6",
    "zstd-7",
    "zstd-8",
    "zstd-9",
    "zstd-10",
    "zstd-11",
    "zstd-12",
    "zstd-13",
    "zstd-14",
    "zstd-15",
    "zstd-16",
    "zstd-17",
    "zstd-18",
    "zstd-19",
    "zstd-fast",
    "zstd-fast-1",
    "zstd-fast-2",
    "zstd-fast-3",
    "zstd-fast-4",
    "zstd-fast-5",
    "zstd-fast-6",
    "zstd-fast-7",
    "zstd-fast-8",
    "zstd-fast-9",
    "zstd-fast-10",
    "zstd-fast-20",
    "zstd-fast-30",
    "zstd-fast-40",
    "zstd-fast-50",
    "zstd-fast-60",
    "zstd-fast-70",
    "zstd-fast-80",
    "zstd-fast-90",
    "zstd-fast-100",
    "zstd-fast-500",
    "zstd-fast-1000",
]
DEDUP = Literal[
    "on",
    "off",
    "verify",
    "sha256",
    "sha256,verify",
    "sha512",
    "sha512,verify",
    "skein",
    "skein,verify",
    "edonr,verify",
    "blake3",
    "blake3,verify",
]
SNAPDEV = Literal["hidden", "visible"]
SNAPDIR = Literal["hidden", "visible", "disabled"]
SYNC = Literal["standard", "always", "disabled"]
XATTR = Literal["off", "sa", "dir"]
CANMOUNT = Literal["off", "on", "noauto"]
NORMALIZATION = Literal["none", "formD", "formKC", "formC", "formKD"]


class SourceValue(BaseModel):
    type: PROP_SRC = Field(description="The source type.")
    value: Multiline[str] | None = Field(description="The source value.")


class PropertyValue(BaseModel):
    raw: str = Field(description="The raw value of the property.")
    source: SourceValue | None = Field(description="The source from where this property received its value.")
    value: int | float | Multiline[str] | bool | None = Field(description="The parsed raw value of the property.")


class ZFSPropertiesEntry(BaseModel):
    aclinherit: PropertyValue = Field(
        default=NotRequired,
        description="Controls how ACEs are inherited for new files/directories.",
    )
    aclmode: PropertyValue = Field(
        default=NotRequired,
        description="Determines how ACLs are modified during chmod operations.",
    )
    acltype: PropertyValue = Field(default=NotRequired, description="Specifies type of ACL to use (off, nfsv4, posix).")
    atime: PropertyValue = Field(
        default=NotRequired,
        description="Controls whether access time is updated on file reads.",
    )
    canmount: PropertyValue = Field(default=NotRequired, description="Controls whether filesystem can be mounted.")
    casesensitivity: PropertyValue = Field(
        default=NotRequired,
        description="Determines filename matching algorithm sensitivity.",
    )
    defaultgroupobjquota: PropertyValue = Field(default=NotRequired, description="Default object quota for new groups.")
    defaultgroupquota: PropertyValue = Field(default=NotRequired, description="Default space quota for new groups.")
    defaultprojectobjquota: PropertyValue = Field(
        default=NotRequired,
        description="Default object quota for new projects.",
    )
    defaultprojectquota: PropertyValue = Field(default=NotRequired, description="Default space quota for new projects.")
    defaultuserobjquota: PropertyValue = Field(default=NotRequired, description="Default object quota for new users.")
    defaultuserquota: PropertyValue = Field(default=NotRequired, description="Default space quota for new users.")
    devices: PropertyValue = Field(default=NotRequired, description="Controls whether device files can be opened.")
    direct: PropertyValue = Field(default=NotRequired, description="Controls direct I/O behavior (standard or always).")
    dnodesize: PropertyValue = Field(default=NotRequired, description="Controls dnode size for new objects.")
    exec: PropertyValue = Field(
        default=NotRequired,
        description="Controls whether programs can be executed from filesystem.",
    )
    filesystem_count: PropertyValue = Field(default=NotRequired, description="(READ-ONLY): Count of child filesystems.")
    filesystem_limit: PropertyValue = Field(
        default=NotRequired,
        description="Maximum number of child filesystems allowed.",
    )
    longname: PropertyValue = Field(default=NotRequired, description="Controls support for long filenames.")
    mounted: PropertyValue = Field(
        default=NotRequired,
        description="(READ-ONLY): Property indicating if filesystem is mounted.",
    )
    mountpoint: PropertyValue = Field(default=NotRequired, description="Controls mount point used for this filesystem.")
    nbmand: PropertyValue = Field(default=NotRequired, description="Controls non-blocking mandatory locking behavior.")
    normalization: PropertyValue = Field(
        default=NotRequired,
        description="Unicode normalization property for filenames.",
    )
    overlay: PropertyValue = Field(default=NotRequired, description="Controls overlay mount behavior.")
    quota: PropertyValue = Field(default=NotRequired, description="Limits space consumed by dataset and descendants.")
    recordsize: PropertyValue = Field(
        default=NotRequired,
        description="Maximum block size for files in this filesystem.",
    )
    refquota: PropertyValue = Field(
        default=NotRequired,
        description="Limits space consumed by dataset itself (no descendants).",
    )
    refreservation: PropertyValue = Field(
        default=NotRequired,
        description="Minimum space reserved for dataset itself (no descendants).",
    )
    relatime: PropertyValue = Field(default=NotRequired, description="Controls relative access time updates.")
    setuid: PropertyValue = Field(
        default=NotRequired,
        description="Controls setuid/setgid bit respect on executable files.",
    )
    sharenfs: PropertyValue = Field(default=NotRequired, description="Controls NFS sharing options for the filesystem.")
    sharesmb: PropertyValue = Field(
        default=NotRequired,
        description="Controls SMB/CIFS sharing options for the filesystem.",
    )
    snapdir: PropertyValue = Field(
        default=NotRequired,
        description="Controls snapshot directory visibility (hidden or visible).",
    )
    special_small_blocks: PropertyValue = Field(
        default=NotRequired,
        description="Size threshold for storing blocks on special vdevs.",
    )
    utf8only: PropertyValue = Field(
        default=NotRequired,
        description="Controls whether only UTF-8 filenames are allowed.",
    )
    version: PropertyValue = Field(default=NotRequired, description="(READ-ONLY): Filesystem version number.")
    volmode: PropertyValue = Field(default=NotRequired, description="Controls volume mode (default, geom, dev, none).")
    vscan: PropertyValue = Field(default=NotRequired, description="Controls virus scanning behavior.")
    xattr: PropertyValue = Field(
        default=NotRequired,
        description="Controls extended attribute behavior (on, off, sa, dir).",
    )
    zoned: PropertyValue = Field(default=NotRequired, description="Controls whether filesystem is managed from a zone.")
    available: PropertyValue = Field(
        default=NotRequired,
        description="Amount of space available to dataset and its children.",
    )
    checksum: PropertyValue = Field(
        default=NotRequired,
        description="Controls checksum algorithm used to verify data integrity.",
    )
    compression: PropertyValue = Field(
        default=NotRequired,
        description="Controls compression algorithm used for this dataset.",
    )
    compressratio: PropertyValue = Field(
        default=NotRequired,
        description="(READ-ONLY): Property showing achieved compression ratio.",
    )
    context: PropertyValue = Field(default=NotRequired, description="SELinux security context for the dataset.")
    copies: PropertyValue = Field(
        default=NotRequired,
        description="Controls number of copies of data stored (1, 2, or 3).",
    )
    createtxg: PropertyValue = Field(
        default=NotRequired,
        description="(READ-ONLY): Transaction group when dataset was created.",
    )
    creation: PropertyValue = Field(default=NotRequired, description="(READ-ONLY): Timestamp when dataset was created.")
    dedup: PropertyValue = Field(default=NotRequired, description="Controls data deduplication for the dataset.")
    defcontext: PropertyValue = Field(
        default=NotRequired,
        description="SELinux default security context for new files.",
    )
    encryption: PropertyValue = Field(
        default=NotRequired,
        description="Controls encryption cipher suite for the dataset.",
    )
    encryptionroot: PropertyValue = Field(
        default=NotRequired,
        description="(READ-ONLY): Property showing encryption root dataset.",
    )
    fscontext: PropertyValue = Field(default=NotRequired, description="SELinux filesystem security context.")
    guid: PropertyValue = Field(
        default=NotRequired,
        description="(READ-ONLY): Globally unique identifier for the dataset.",
    )
    keyformat: PropertyValue = Field(
        default=NotRequired,
        description="Encryption key format (raw, hex, or passphrase).",
    )
    keylocation: PropertyValue = Field(default=NotRequired, description="Location where encryption key is stored.")
    keystatus: PropertyValue = Field(
        default=NotRequired,
        description="(READ-ONLY): Encryption key status (available/unavailable).",
    )
    logbias: PropertyValue = Field(
        default=NotRequired,
        description="Controls ZIL write behavior (latency or throughput).",
    )
    logicalreferenced: PropertyValue = Field(
        default=NotRequired,
        description="(READ-ONLY): Logical space referenced by dataset.",
    )
    logicalused: PropertyValue = Field(
        default=NotRequired,
        description="(READ-ONLY): Logical space used by dataset and descendants.",
    )
    mlslabel: PropertyValue = Field(default=NotRequired, description="Multi-level security label for the dataset.")
    objsetid: PropertyValue = Field(
        default=NotRequired,
        description="(READ-ONLY): Object set identifier for the dataset.",
    )
    origin: PropertyValue = Field(
        default=NotRequired,
        description="(READ-ONLY): Snapshot this dataset was cloned from.",
    )
    pbkdf2iters: PropertyValue = Field(
        default=NotRequired,
        description="Number of PBKDF2 iterations for key derivation.",
    )
    prefetch: PropertyValue = Field(
        default=NotRequired,
        description="Controls prefetch behavior (all, metadata, or none).",
    )
    primarycache: PropertyValue = Field(
        default=NotRequired,
        description="Controls primary cache usage (all, metadata, or none).",
    )
    readonly: PropertyValue = Field(default=NotRequired, description="Controls whether dataset can be modified.")
    receive_resume_token: PropertyValue = Field(
        default=NotRequired,
        description="(READ-ONLY): Token for resuming interrupted zfs receive.",
    )
    redact_snaps: PropertyValue = Field(default=NotRequired, description="(READ-ONLY): List of redaction snapshots.")
    redundant_metadata: PropertyValue = Field(
        default=NotRequired,
        description="Controls redundant metadata storage (all or most).",
    )
    refcompressratio: PropertyValue = Field(
        default=NotRequired,
        description="(READ-ONLY): Compression ratio for referenced data.",
    )
    referenced: PropertyValue = Field(default=NotRequired, description="(READ-ONLY): Space referenced by this dataset.")
    reservation: PropertyValue = Field(
        default=NotRequired,
        description="Minimum space reserved for dataset and descendants.",
    )
    rootcontext: PropertyValue = Field(default=NotRequired, description="SELinux root directory security context.")
    secondarycache: PropertyValue = Field(
        default=NotRequired,
        description="Controls secondary cache usage (all, metadata, or none).",
    )
    snapdev: PropertyValue = Field(
        default=NotRequired,
        description="Controls snapshot device visibility (hidden or visible).",
    )
    snapshot_count: PropertyValue = Field(
        default=NotRequired,
        description="(READ-ONLY): Count of snapshots in this dataset.",
    )
    snapshot_limit: PropertyValue = Field(default=NotRequired, description="Maximum number of snapshots allowed.")
    snapshots_changed: PropertyValue = Field(
        default=NotRequired,
        description="(READ-ONLY): Property indicating snapshot changes.",
    )
    sync: PropertyValue = Field(
        default=NotRequired,
        description="Controls synchronous write behavior (standard, always, disabled).",
    )
    type: PropertyValue | None = Field(
        default=NotRequired,
        description="(READ-ONLY): Type of ZFS dataset (filesystem, volume, etc).",
    )
    used: PropertyValue = Field(default=NotRequired, description="(READ-ONLY): Space used by dataset and descendants.")
    usedbychildren: PropertyValue = Field(default=NotRequired, description="(READ-ONLY): Space used by child datasets.")
    usedbydataset: PropertyValue = Field(
        default=NotRequired,
        description="(READ-ONLY): Space used by this dataset itself.",
    )
    usedbyrefreservation: PropertyValue = Field(
        default=NotRequired,
        description="(READ-ONLY): Space used by refreservation.",
    )
    usedbysnapshots: PropertyValue = Field(default=NotRequired, description="(READ-ONLY): Space used by snapshots.")
    written: PropertyValue = Field(
        default=NotRequired,
        description="(READ-ONLY): Space referenced since previous snapshot.",
    )
    refreservation: PropertyValue = Field(default=NotRequired, description="Minimum space reserved for volume itself.")
    volblocksize: PropertyValue = Field(default=NotRequired, description="Block size for volume (typically 8K or 16K).")
    volmode: PropertyValue = Field(default=NotRequired, description="Controls volume mode (default, geom, dev, none).")
    volsize: PropertyValue = Field(default=NotRequired, description="Logical size of the volume.")
    volthreading: PropertyValue = Field(default=NotRequired, description="Controls volume threading behavior.")


class ZFSResourceEntry(BaseModel):
    createtxg: int = Field(description="Transaction group when resource was created.")
    guid: int = Field(description="Globally unique identifier for the resource.")
    name: str = Field(description="The name of the zfs resource.")
    pool: str = Field(description="The name of the zpool that the zfs resouce is associated to.")
    properties: ZFSPropertiesEntry | None = Field(description="The zfs properties for the resource.")
    type: Literal["FILESYSTEM", "VOLUME"] = Field(description="The type of ZFS resource.")
    user_properties: dict[str, str] | None = Field(
        description="Custom metadata properties with colon-separated names (max 256 chars).",
    )
    children: list | None = Field(description="The children of this zfs resource.")
    tier: TierInfo | None = Field(
        default=None,
        description=(
            "Tier classification for FILESYSTEM resources. None if not requested, not applicable, or "
            "deduplication is enabled on the dataset."
        ),
    )


class ZFSResourceQuery(BaseModel):
    paths: UniqueList[str] | set[str] = Field(
        default=list(),
        description=(
            "A list of zfs filesystem or volume paths to be queried. In almost all scenarios, you should provide a path"
            " of what you want to query. By providing path(s) here, it allows the API to apply optimizations so that "
            "the requested information is retrieved as efficiently and quickly as possible. A path that does not "
            "exist is skipped rather than reported as an error.\n"
            "\n"
            "Example 1:\n"
            '    {"paths": ["tank/foo"]} will query the relevant information for this resource only.\n'
            "Example 2:\n"
            '    {"paths": ["tank/foo", "dozer/test"]} will query the relevant information for these resources '
            "only.\n"
            "\n"
            "NOTE:\n"
            "    paths must be non-overlapping if `get_children` is True or `max_depth` is greater than 0.\n"
            "    (i.e. this won't work and will raise a validation error)\n"
            "        {\n"
            '            "paths": ["tank/foo1", "tank/foo1/foo2"],\n'
            '            "get_children": True\n'
            "        }"
        ),
    )
    properties: list[str] | None = Field(
        default=list(),
        description=(
            "A list of zfs properties to be retrieved. Defaults to an empty list which will return a default set of zfs"
            " properties. Setting this to None will retrieve no zfs properties."
        ),
    )
    get_user_properties: bool = Field(default=False, description="Retrieve user properties for zfs resource(s).")
    get_source: bool = Field(default=False, description="Retrieve source information for a zfs property.")
    nest_results: bool = Field(
        default=False,
        description=(
            "Return a nested object that associates all children to their respective parents in the filesystem. By "
            "default, each zfs resource is returned as a separate item in the array and is not associated to its "
            "parent."
        ),
    )
    get_children: bool = Field(default=False, description="Retrieve children information for the zfs resource.")
    max_depth: int = Field(
        default=0,
        ge=0,
        description=(
            "Maximum depth to recurse when retrieving children. A value of 0 means unlimited recursion (default "
            "behavior). A value greater than 0 limits the recursion to that many levels deep.\n"
            "\n"
            "When max_depth > 0, get_children is automatically enabled if not already set.\n"
            "\n"
            "Examples:\n"
            "    max_depth=0: Retrieve all descendants (unlimited depth).\n"
            "    max_depth=1: Retrieve only immediate children.\n"
            "    max_depth=2: Retrieve children and grandchildren.\n"
            "    max_depth=3: Retrieve up to great-grandchildren.\n"
            "\n"
            "Note: When max_depth > 0 is specified, it takes priority over get_children. The depth is measured from the"
            " specified path(s), not from the pool root."
        ),
    )
    exclude_internal_paths: Private[bool] = Field(default=True, description="Exclude internal paths.")
    get_tier: bool = Field(
        default=False,
        description=(
            "Retrieve tier classification (REGULAR/PERFORMANCE) for FILESYSTEM resources. Requires an active Enterprise"
            " license with ZFS tiering enabled."
        ),
    )


class ZFSResourceListArgs(BaseModel):
    data: ZFSResourceQuery = Field(
        default_factory=ZFSResourceQuery,
        description="Query parameters for retrieving ZFS resource information.",
    )


class ZFSResourceListResult(BaseModel):
    result: list[ZFSResourceEntry]


class ZFSResourceQueryArgs(ZFSResourceListArgs):
    pass


class ZFSResourceQueryResult(ZFSResourceListResult):
    pass


class ZFSResourceCreateEncryption(BaseModel):
    """Exactly one of `key`, `passphrase`, or `generate_key` must be provided."""

    generate_key: bool = Field(
        default=False,
        description="Automatically generate a 64-character hex key for the new encryption root.",
    )
    key: Secret[Annotated[str, Field(min_length=64, max_length=64, pattern=r"^[0-9a-fA-F]+$")] | None] = Field(
        default=None,
        description="A 64-character hex-encoded key for the new encryption root.",
    )
    passphrase: Secret[Annotated[str, Field(min_length=8)] | None] = Field(
        default=None,
        description=(
            "A passphrase (at least 8 characters) for the new encryption root. Passphrases are never stored by the "
            "system. The resource can only be unlocked by someone who knows it."
        ),
    )
    pbkdf2iters: int = Field(
        ge=1_300_000,
        default=1_300_000,
        description=(
            "Number of PBKDF2 iterations for key derivation from the passphrase. Only meaningful together with "
            "`passphrase`. Higher values improve resistance to brute force attacks but increase unlock time."
        ),
    )


class ZFSResourceCreateProperties(BaseModel):
    """ZFS properties that may be set at creation time.

    Each field is the native ZFS property name and values are handed to ZFS verbatim.
    A field left as null is simply not sent to ZFS so the property inherits from the parent as usual.
    Fields marked `Private` are settable by internal callers only.
    """

    aclinherit: ACLINHERIT | None = Field(
        default=None,
        description="ACL inheritance behavior for new files and directories.",
    )
    aclmode: ACLMODE | None = Field(default=None, description="How ACLs are modified during chmod operations.")
    acltype: ACLTYPE | None = Field(default=None, description="The type of ACL to use (off, posix, or nfsv4).")
    atime: ON_OFF | None = Field(default=None, description="Whether file access times are updated on read.")
    casesensitivity: CASESENSITIVITY | None = Field(
        default=None,
        description="Filename matching sensitivity. Settable at creation time only.",
    )
    checksum: ZFSResourceChecksum | None = Field(
        default=None, description="Checksum algorithm used to verify data integrity."
    )
    compression: ZFSResourceCompression | None = Field(
        default=None, description="Compression algorithm for the resource."
    )
    copies: Annotated[int, Field(ge=1, le=3)] | None = Field(
        default=None,
        description="Number of copies of data blocks to store (1, 2, or 3).",
    )
    dedup: DEDUP | None = Field(default=None, description="Deduplication setting for the resource.")
    exec: ON_OFF | None = Field(default=None, description="Whether programs can be executed from the filesystem.")
    quota: ZFSSpaceLimit | None = Field(
        default=None,
        description=(
            "Maximum space the dataset and its descendants may consume. Takes a size as described for 'volsize'. "
            "'none' or 0 removes the limit."
        ),
    )
    readonly: ON_OFF | None = Field(default=None, description="Whether the resource can be modified.")
    recordsize: ZFSSize | None = Field(
        default=None,
        description="Suggested block size for files in the filesystem. Takes a size as described for 'volsize'.",
    )
    refquota: ZFSSpaceLimit | None = Field(
        default=None,
        description=(
            "Maximum space the dataset itself may consume. Takes a size as described for 'volsize'. 'none' or 0 "
            "removes the limit."
        ),
    )
    refreservation: ZFSSpaceLimit | Literal["auto"] | None = Field(
        default=None,
        description=(
            "Minimum space reserved for the resource itself. Takes a size as described for 'volsize'. For a "
            "VOLUME, 'auto' (the default) reserves the volsize plus metadata and raidz/draid overhead. Set to "
            "'none' or 0 to create a sparse volume."
        ),
    )
    reservation: ZFSSpaceLimit | None = Field(
        default=None,
        description=(
            "Minimum space reserved for the dataset and its descendants. Takes a size as described for 'volsize'. "
            "'none' or 0 removes the reservation."
        ),
    )
    snapdev: SNAPDEV | None = Field(default=None, description="Snapshot device visibility under /dev/zvol.")
    snapdir: SNAPDIR | None = Field(default=None, description="Visibility of the .zfs/snapshot directory.")
    special_small_blocks: ZFSSize | None = Field(
        default=None,
        description=(
            "Size threshold below which blocks are stored on the SPECIAL vdev. Takes a size as described for "
            "'volsize'. 0 stores no data blocks on the SPECIAL vdev."
        ),
    )
    sync: SYNC | None = Field(default=None, description="Synchronous write behavior.")
    volblocksize: ZFSSize | None = Field(
        default=None,
        description=(
            "Block size of the volume. Takes a size as described for 'volsize'. Settable at creation time only."
        ),
    )
    volsize: Annotated[ZFSSize, Field(gt=0)] | None = Field(
        default=None,
        description=(
            "Logical size of the volume. Required when creating a VOLUME. A byte count, or a string with a binary "
            "suffix (K, M, G, T, P or E, optionally followed by B or iB) such as '128K'. A fractional value such as "
            "'1.5M' is accepted only when it is a whole number of bytes. Must be greater than zero."
        ),
    )
    xattr: XATTR | None = Field(
        default=None,
        description="Extended attribute storage mode. Defaults to 'sa' for performance.",
    )
    # Internal-only properties. Hidden from the published schema and rejected for
    # API callers exactly like an unknown property (see `Private`). Internal callers
    # construct this model directly. Each is a foot-gun for API users but a
    # requirement for system-managed datasets (.system, ix-apps, containers).
    canmount: Private[CANMOUNT | None] = Field(
        default=None,
        description=(
            "Whether the filesystem is mounted after creation (on, off, or noauto). Anything but on leaves the "
            "new filesystem unmounted for the caller to mount itself."
        ),
    )
    encryption: Private[Literal["off"] | None] = Field(
        default=None,
        description=(
            "Set to off to create an unencrypted resource beneath an encrypted parent so system datasets stay "
            "usable while a passphrase-encrypted pool is locked. Enabling encryption goes through the "
            "`encryption` argument, never through this property."
        ),
    )
    mountpoint: Private[str | None] = Field(
        default=None,
        description=(
            "Mount point of the filesystem, or legacy / none. API callers always get the TrueNAS default "
            "beneath /mnt/<pool>; system datasets need legacy or a fixed location."
        ),
    )
    normalization: Private[NORMALIZATION | None] = Field(
        default=None,
        description="Unicode normalization applied to filenames. Settable at creation time only.",
    )
    overlay: Private[ON_OFF | None] = Field(
        default=None,
        description="Whether the filesystem may be mounted over a non-empty directory.",
    )
    prefetch: Private[CACHE | None] = Field(
        default=None,
        description="Prefetch behavior for the resource (all, metadata, or none).",
    )
    primarycache: Private[CACHE | None] = Field(
        default=None,
        description="What the ARC caches for this resource (all, metadata, or none).",
    )
    secondarycache: Private[CACHE | None] = Field(
        default=None,
        description="What the L2ARC caches for this resource (all, metadata, or none).",
    )
    setuid: Private[ON_OFF | None] = Field(
        default=None,
        description="Whether the setuid and setgid bits are honored on the filesystem.",
    )
    utf8only: Private[ON_OFF | None] = Field(
        default=None,
        description="Whether only UTF-8 filenames are allowed. Settable at creation time only.",
    )


ZFSResourceShareType = Literal["smb", "multiprotocol", "nfs", "apps"]


class ZFSResourceCreateArgsData(BaseModel):
    path: DATASET_NAME = Field(
        description=(
            "Path of the zfs resource (dataset or volume) to be created, of the form 'pool/name'. It must be a valid "
            "ZFS name and may not contain '%' or end in a space. Snapshot paths are not accepted; use "
            "`zfs.resource.snapshot.create`."
        ),
    )
    type: Literal["FILESYSTEM", "VOLUME"] = Field(
        default="FILESYSTEM",
        description=(
            "The type of ZFS resource to create. A FILESYSTEM is a mountable dataset; a VOLUME (zvol) is a virtual "
            "block device."
        ),
    )
    properties: ZFSResourceCreateProperties = Field(
        default_factory=ZFSResourceCreateProperties,
        description=(
            "ZFS properties to set at creation time. Values are handed to ZFS verbatim and canonicalized by ZFS "
            "itself. Read the returned entry for the effective values. A property left as null is simply not sent "
            "to ZFS and inherits from the parent as usual. Any property not in this model may not be set at "
            "creation time.\n"
            "\n"
            "Creating a VOLUME requires 'volsize'. Volumes are thick-provisioned by default ('refreservation' "
            "defaults to 'auto', which reserves the volsize plus metadata and raidz/draid overhead, like `zfs "
            "create -V`). Set 'refreservation' to 'none' to create a sparse (thin) volume.\n"
            "\n"
            "A FILESYSTEM defaults 'xattr' to 'sa' (a TrueNAS performance default) unless explicitly specified. An "
            "explicit 'acltype' also defaults the coupled acl properties. An nfsv4 acltype defaults 'aclinherit' to "
            "'passthrough' while a posix or off acltype defaults both 'aclmode' and 'aclinherit' to 'discard'.\n"
            "\n"
            "Encryption is configured through the `encryption` argument and shares are managed with the "
            "`sharing.nfs` and `sharing.smb` APIs. Neither may be configured through these properties."
        ),
    )
    user_properties: dict[str, str] = Field(
        default={},
        description=(
            "User properties to set at creation time. Property names must contain a colon (e.g. 'org.truenas:custom')."
        ),
    )
    create_ancestors: bool = Field(
        default=False,
        description="Create any missing ancestor filesystems.",
    )
    encryption: ZFSResourceCreateEncryption | None = Field(
        default=None,
        description=(
            "Make the new resource its own ZFS encryption root, encrypted (aes-256-gcm) with the given key or "
            "passphrase. When omitted (the default), the resource simply inherits its parent's encryption state. A "
            "child of an encrypted parent is encrypted as part of the parent's encryption root, a child of an "
            "unencrypted parent is unencrypted.\n"
            "\n"
            "A key-encrypted root may NOT be created beneath a passphrase-encrypted parent. Such a child could "
            "not be unlocked while its parent is locked."
        ),
    )
    share_type: ZFSResourceShareType | None = Field(
        default=None,
        description=(
            "Prepare a FILESYSTEM for sharing. The preset fills the unset properties listed by "
            "`zfs.resource.share_type_choices`; sending one of those properties with a different value is an error. "
            "The new filesystem gets the parent's inheritable NFSv4 ACL or, for `smb` and `apps`, the "
            "NFS4_RESTRICTED template when the parent has none. `apps` also grants the apps user modify access. "
            "Applies to a FILESYSTEM only. The preset is not stored."
        ),
    )
    force_size: bool = Field(
        default=False,
        description=(
            "Skip the check that refuses a VOLUME whose 'volsize' exceeds 80% of the space available to it. ZFS "
            "still refuses a thick volume whose reservation it cannot back, and the volume is then not created. "
            "Applies to a VOLUME only."
        ),
    )
    bypass: Private[bool] = Field(
        default=False,
        description=(
            'If true, will bypass the safety checks that prevent creating zfs resources under "protected" paths. '
            "It also skips the existing-mountpoint check, the refusal to create beneath an unencrypted dataset "
            "inside an encrypted one, the refusal of an inherited nfsv4/discard pair, the dRAID recordsize "
            "default and floor, the tier pin of `special_small_blocks` and the `aclmode`/`aclinherit` defaults "
            "that follow an explicit `acltype`."
        ),
    )


class ZFSResourceCreateArgs(BaseModel):
    data: ZFSResourceCreateArgsData = Field(description="Create parameters for creating a ZFS resource.")


class ZFSResourceCreateResult(BaseModel):
    result: ZFSResourceEntry


class ZFSResourceSetProperties(ZFSResourceCreateProperties):
    """ZFS properties that may be changed on an existing resource."""

    casesensitivity: Excluded = excluded_field()
    volblocksize: Excluded = excluded_field()
    refreservation: ZFSSpaceLimit | Literal["auto"] | None = Field(
        default=None,
        description=(
            "Minimum space reserved for the resource itself. Takes a size as described for 'volsize'. 'none' or 0 "
            "removes the reservation. 'auto' reserves the space the volume's size requires and is accepted for "
            "volumes only. Giving it together with a 'volsize' grow replaces the automatic re-reservation "
            "described for 'volsize'."
        ),
    )
    volsize: ZFSSize | None = Field(
        default=None,
        description=(
            "Logical size of the volume. A byte count, or a string with a binary suffix (K, M, G, T, P or E, "
            "optionally followed by B or iB) such as '128K'. A fractional value such as '1.5M' is accepted only when "
            "it is a whole number of bytes. It may only grow. A grow on a volume whose 'refreservation' equals its "
            "current size, or is what 'auto' computes for it, re-reserves the volume automatically, as "
            "'refreservation' 'auto' does, unless 'refreservation' is given in the same request."
        ),
    )
    normalization: Excluded = excluded_field()
    utf8only: Excluded = excluded_field()
    encryption: Excluded = excluded_field()
    volthreading: Private[ON_OFF | None] = Field(
        default=None,
        description="Whether a volume's I/O is handed to ZFS worker threads. Accepted for volumes only.",
    )


class ZFSResourceSetArgsData(BaseModel):
    path: DATASET_NAME = Field(
        description=(
            "Path of the zfs resource (dataset or volume) to be updated. Must be of the form 'pool/name'. Snapshot "
            "paths (containing '@') are not accepted."
        ),
    )
    properties: ZFSResourceSetProperties = Field(
        default_factory=ZFSResourceSetProperties,
        description=(
            "ZFS properties to set. Values are handed to ZFS verbatim and canonicalized by ZFS itself. Read the "
            "returned entry for the effective values. A property left as null is not touched. Any property not in "
            "this model may not be changed here.\n"
            "\n"
            "An explicit 'acltype' also defaults the coupled acl properties unless they are given. An nfsv4 acltype "
            "defaults 'aclinherit' to 'passthrough' while a posix or off acltype defaults both 'aclmode' and "
            "'aclinherit' to 'discard'.\n"
            "\n"
            "A volume's 'volsize' may only grow. Encryption is managed with the `zfs.resource.encryption` methods and "
            "shares with the `sharing.nfs` and `sharing.smb` APIs. Neither may be configured through these "
            "properties."
        ),
    )
    user_properties: dict[str, str] = Field(
        default={},
        description=(
            "User properties to set or overwrite, keyed by their full name (e.g. 'org.truenas:custom'). A name must "
            "contain a colon, may consist only of lowercase letters, digits and the characters ':', '.', '_' and "
            "'-', and must be shorter than 256 characters. A value may be at most 1024 characters long."
        ),
    )
    inherit: list[str] = Field(
        default=[],
        description=(
            "Property names to reset to their inherited value, as `zfs inherit` does. A native property must be one "
            "of those settable through `properties` except `quota`, `refquota`, `reservation`, `refreservation` and "
            "`volsize`, which have no inherited value. A user property name must contain a colon; inheriting one "
            "removes it from this resource. On a filesystem, inheriting `acltype` also inherits `aclmode` and "
            "`aclinherit` unless those are given in `properties`. On a pool's root dataset the property returns to "
            "its ZFS default."
        ),
    )
    force_size: bool = Field(
        default=False,
        description=(
            "Skip the check that refuses a 'volsize' above 80% of the space available to the VOLUME. ZFS still "
            "refuses a grow whose reservation it cannot back. Applies to a VOLUME only."
        ),
    )
    bypass: Private[bool] = Field(
        default=False,
        description=(
            'If true, will bypass the safety check that prevents changing zfs resources under "protected" paths.'
        ),
    )


class ZFSResourceSetArgs(BaseModel):
    data: ZFSResourceSetArgsData = Field(description="Set parameters for changing a ZFS resource.")


class ZFSResourceSetResult(BaseModel):
    result: ZFSResourceEntry


class ZFSResourceDestroyArgsData(BaseModel):
    path: NonEmptyString = Field(
        description=(
            "Path of the zfs resource (dataset or volume) to be destroyed. Must be of the form 'pool/name'. It cannot "
            "be an absolute path or end with '/'. Snapshot paths (containing '@') are not accepted. One must use "
            "`zfs.resource.snapshot.destroy` instead."
        ),
    )
    recursive: bool = Field(
        default=False,
        description=(
            "Recursively destroy all descendants of the resource, including child datasets, snapshots, and holds. "
            "Rejected if clones of them exist elsewhere in the pool, unless `destroy_clones` is set."
        ),
    )
    destroy_clones: bool = Field(
        default=False,
        description="With `recursive`, also destroy the clones that exist elsewhere in the pool.",
    )


class ZFSResourceDestroyArgs(BaseModel):
    data: ZFSResourceDestroyArgsData = Field(description="Parameters.")


class ZFSResourceDestroyResult(BaseModel):
    result: None


class ZFSResourceChecksumChoicesArgs(BaseModel):
    pass


class ZFSResourceChecksumChoicesResult(BaseModel):
    result: dict[str, str] = Field(description="Object mapping checksum algorithm names to their descriptions.")


class ZFSResourceCompressionChoicesArgs(BaseModel):
    pass


class ZFSResourceCompressionChoicesResult(BaseModel):
    result: dict[str, str] = Field(description="Object mapping compression algorithm names to their descriptions.")


class ZFSResourceShareTypeChoicesArgs(BaseModel):
    pass


class ZFSResourceShareTypeChoicesResult(BaseModel):
    result: dict[str, dict[str, str]] = Field(
        description="Object mapping each share_type to the native properties it sets and their values."
    )


class ZFSResourceRecordsizeChoicesArgs(BaseModel):
    pool_name: str | None = Field(
        default=None,
        description="Optional pool name to get record size choices for. If not provided, returns general choices.",
    )


class ZFSResourceRecordsizeChoicesResult(BaseModel):
    result: list[str] = Field(description="Array of available record size options for filesystem datasets.")


class ZFSResourceRecommendedZvolBlocksizeArgs(BaseModel):
    pool: str = Field(description="The pool name to get the recommended volume block size for.")


class ZFSResourceRecommendedZvolBlocksizeResult(BaseModel):
    result: str = Field(description="The recommended block size for volumes on this pool.")


class ZFSResourceAttachmentsArgs(BaseModel):
    path: str = Field(description="Path of the zfs resource (filesystem or volume) whose dependents to list.")


class ZFSResourceAttachmentsResult(BaseModel):
    result: list[PoolAttachment] = Field(
        description="Array of the shares, tasks and services using the resource, grouped by kind."
    )


class ZFSResourceProcessesArgs(BaseModel):
    path: str = Field(description="Path of the zfs resource to list processes for.")


class ZFSResourceProcessesResult(BaseModel):
    result: list[PoolProcess] = Field(description="Array of processes with open files on the resource.")


class ZFSResourceRenameArgsData(BaseModel):
    current_name: DATASET_NAME = Field(
        description=(
            "The existing name of the zfs resource to be renamed. Snapshot paths (containing '@') are not accepted; "
            "use `zfs.resource.snapshot.rename` instead."
        ),
    )
    new_name: DATASET_NAME = Field(
        description=(
            "The new name for the zfs resource. It must stay within the same pool and may contain alphanumeric "
            "characters along with underscore, hyphen, colon and period."
        ),
    )
    no_unmount: bool = Field(
        default=False,
        description=(
            "Do not remount filesystems during the rename. A filesystem whose mountpoint property is legacy or none "
            "is never unmounted regardless of this setting."
        ),
    )
    force_unmount: bool = Field(
        default=True,
        description=(
            "Force unmount any filesystem that has to be unmounted in the process. Must be set to false when "
            "`no_unmount` is set."
        ),
    )
    force: bool = Field(
        default=False,
        description=(
            "Acknowledge that no check is made whether the resource is in use. Renaming an active resource may "
            "disrupt SMB shares, iSCSI targets, snapshot tasks, replication and other services. The rename is "
            "refused unless this is set."
        ),
    )
    bypass: Private[bool] = Field(
        default=False,
        description=(
            'If true, will bypass the safety checks that prevent renaming zfs resources under "protected" paths.'
        ),
    )


class ZFSResourceRenameArgs(BaseModel):
    data: ZFSResourceRenameArgsData = Field(description="Rename parameters for renaming a ZFS resource.")


class ZFSResourceRenameResult(BaseModel):
    result: None


class ZFSResourcePromoteArgsData(BaseModel):
    path: DATASET_NAME = Field(description="Path of the cloned zfs resource to be promoted.")


class ZFSResourcePromoteArgs(BaseModel):
    data: ZFSResourcePromoteArgsData = Field(description="Promote parameters for promoting a ZFS clone.")


class ZFSResourcePromoteResult(BaseModel):
    result: None


class ZFSResourceSetChange(BaseModel):
    properties: dict[str, PropertyValue] | None = Field(
        description=(
            "The native properties the operation set, inherited or derived, with their values as read back after the "
            "write. Properties it did not touch are absent."
        ),
    )
    user_properties: dict[str, str] | None = Field(
        description=(
            "The user properties as read back after the write, named as `zfs.resource.list` names them. Null when "
            "the operation touched no user property."
        ),
    )
    inherited: list[str] = Field(description="The property names the operation reset to their inherited value.")
    descendants_affected: bool = Field(
        description=(
            "Means an inherited property value below `id` may have changed. It does not cover space accounting: a "
            "quota set here changes the space available to every descendant without setting this flag."
        ),
    )


class ZFSResourceListAddedEvent(BaseModel):
    id: str = Field(description="Path of the filesystem or volume that was created or renamed into place.")
    fields: ZFSResourceEntry = Field(description="The resource as read back after the operation.")


class ZFSResourceListChangedEvent(BaseModel):
    id: str = Field(description="Path of the filesystem or volume that changed.")
    fields: ZFSResourceSetChange = Field(
        description="What the operation changed. Only the properties it touched are present.",
    )


class ZFSResourceListRemovedEvent(BaseModel):
    id: str = Field(description="Path of the filesystem or volume that was destroyed or renamed away.")
