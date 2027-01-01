from typing import Literal

from middlewared.api.base import (
    Field,
    NonEmptyString,
    model,
)

from .filesystem_compatibility import FilesystemCompatibilityPathConsumer
from .zfs_tier import TierInfo

__all__ = [
    "WebshareEntry",
    "WebshareUpdateArgs",
    "WebshareUpdate",
    "WebshareUpdateResult",
    "WebshareBindipChoicesArgs",
    "WebshareBindipChoicesResult",
    "SharingWebshareEntry",
    "SharingWebshareCreate",
    "SharingWebshareOptions",
    "SharingWebsharePathCompatibilityChecksArgs",
    "SharingWebsharePathCompatibilityChecksResult",
    "SharingWebshareCreateArgs",
    "SharingWebshareCreateResult",
    "SharingWebshareUpdate",
    "SharingWebshareUpdateArgs",
    "SharingWebshareUpdateResult",
    "SharingWebshareDeleteArgs",
    "SharingWebshareDeleteResult",
]


@model
class WebshareEntry:
    """TrueNAS Webshare server configuration."""

    id: int = Field(description="Unique identifier for the Webshare service configuration.")
    bindip: list[str] = Field(description="List of IP addresses used by the TrueNAS Webshare server.")
    search: bool = Field(description="Search indexing is enabled.")
    passkey: Literal["ENABLED", "DISABLED", "REQUIRED"] = Field(description="Passkey authentication mode.")
    groups: list[str] = Field(
        description="A list of AD/LDAP group names whose members will be granted access to Webshare.",
    )
    mcp_enabled: bool = Field(
        description=(
            "Enable the Webshare Model Context Protocol (MCP) server, which lets users connect an AI assistant to their"
            " Webshare files."
        ),
    )
    mcp_allowed_groups: list[NonEmptyString] = Field(
        description=(
            "Groups whose members may connect an AI assistant to Webshare. Each group must also grant Webshare access:"
            " `truenas_webshare` or a group listed in `groups`. At least one group is required when `mcp_enabled` is"
            " set."
        ),
    )
    mcp_allow_write: bool = Field(
        description=(
            "Allow the AI assistant to create new files and directories. It can never overwrite, delete, or rename"
            " existing files. When unset, access is read-only."
        ),
    )


@model(update=True, omit=("id",))
class WebshareUpdate(WebshareEntry):
    pass


@model
class WebshareUpdateArgs:
    webshare_update: WebshareUpdate = Field(description="Updated webshare configuration data.")


@model
class WebshareUpdateResult:
    result: WebshareEntry = Field(description="The updated Webshare service configuration.")


@model
class WebshareBindipChoicesArgs:
    pass


@model
class WebshareBindipChoicesResult:
    result: dict[str, str] = Field(description="Available IP addresses that Webshare service can bind to.")


@model
class SharingWebshareEntry:
    """Webshare share entry on the TrueNAS server."""

    id: int = Field(description="Unique identifier for this Webshare share.")
    name: NonEmptyString = Field(description="Webshare share name.")
    path: NonEmptyString = Field(
        description=(
            "Local server path to share by using the Webshare protocol. The path must start with `/mnt/` and must be in"
            " a ZFS pool."
        ),
    )
    dataset: str | None = Field(
        description="Dataset name component of the path (e.g., 'tank/webshare'). Null if path cannot be resolved.",
    )
    relative_path: str | None = Field(
        description=(
            "Relative path component within the dataset (e.g., 'subdir/data'). Null if path cannot be resolved."
        ),
    )
    enabled: bool = Field(default=True, description="If unset, the Webshare share is not available.")
    readonly: bool = Field(
        default=False,
        description=("If set, Webshare users cannot create or change files and directories in the share."),
    )
    is_home_base: bool = Field(
        default=False,
        description=(
            "If set, this share is used as the base path for user home directories. Only one share can have this "
            "enabled."
        ),
    )
    locked: bool | None = Field(
        description=(
            "Read-only value indicating whether the share is located on a locked dataset.\n"
            "\n"
            "Returns:\n"
            "    - True: The share is in a locked dataset.\n"
            "    - False: The share is not in a locked dataset.\n"
            "    - None: Lock status is not available because path locking information was not requested."
        ),
    )
    tier: TierInfo | None = Field(
        default=None,
        description=(
            "Storage tier in which the share's underlying dataset is located. This field is read-only; configure the "
            "dataset's tier via `zfs.tier.dataset_set_tier`.\n"
            "\n"
            "NOTE: this is a licensed feature. Will be `null` if TrueNAS is unlicensed, if tiering is disabled, or if "
            "the pool has no SPECIAL vdev."
        ),
    )


@model(omit=("id", "dataset", "relative_path", "locked", "tier"))
class SharingWebshareCreate(SharingWebshareEntry):
    pass


@model
class SharingWebshareOptions:
    force_path_conflicts: bool = Field(
        default=True,  # FIXME: Set to False when UI part is ready
        description="Proceed even if the path is also used by another conflicting consumer. Without it, such a path is "
        "rejected and the conflicting consumers are named.",
    )


@model
class SharingWebsharePathCompatibilityChecksArgs:
    paths: list[NonEmptyString] = Field(description="The host paths a Webshare share wants to use.")


@model
class SharingWebsharePathCompatibilityChecksResult:
    result: dict[str, list[FilesystemCompatibilityPathConsumer]] = Field(
        description="Every path with the consumers that conflict with a Webshare share on it. "
        "The list is empty when none does.",
    )


@model
class SharingWebshareCreateArgs:
    data: SharingWebshareCreate = Field(description="Webshare share configuration data for the new share.")
    options: SharingWebshareOptions = Field(
        default=SharingWebshareOptions(), description="Options for the path the share uses."
    )


@model
class SharingWebshareCreateResult:
    result: SharingWebshareEntry = Field(description="The created Webshare share configuration.")


@model(update=True)
class SharingWebshareUpdate(SharingWebshareCreate):
    pass


@model
class SharingWebshareUpdateArgs:
    id: int = Field(description="ID of the Webshare share to update.")
    data: SharingWebshareUpdate = Field(description="Updated Webshare share configuration data.")
    options: SharingWebshareOptions = Field(
        default=SharingWebshareOptions(), description="Options for the path the share uses."
    )


@model
class SharingWebshareUpdateResult:
    result: SharingWebshareEntry = Field(description="The updated Webshare share configuration.")


@model
class SharingWebshareDeleteArgs:
    id: int = Field(description="ID of the Webshare share to delete.")


@model
class SharingWebshareDeleteResult:
    result: None
