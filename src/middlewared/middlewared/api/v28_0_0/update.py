from __future__ import annotations

from typing import Literal

from middlewared.api.base import (
    Field,
    LongString,
    Multiline,
    model,
)

__all__ = [
    "UpdateConfigSafeEntry",
    "UpdateEntry",
    "UpdateUpdate",
    "UpdateUpdateArgs",
    "UpdateUpdateResult",
    "UpdateProfileChoice",
    "UpdateProfileChoicesArgs",
    "UpdateProfileChoicesResult",
    "UpdateStatusCode",
    "UpdateStatus",
    "UpdateStatusCurrentVersion",
    "UpdateStatusError",
    "UpdateStatusNewVersion",
    "UpdateStatusStatus",
    "UpdateDownloadProgress",
    "UpdateStatusArgs",
    "UpdateStatusResult",
    "UpdateStatusChangedEvent",
    "UpdateAvailableVersion",
    "UpdateAvailableVersionsArgs",
    "UpdateAvailableVersionsResult",
    "UpdateDownloadArgs",
    "UpdateDownloadResult",
    "UpdateFileOptions",
    "UpdateFileArgs",
    "UpdateFileResult",
    "UpdateManualOptions",
    "UpdateManualArgs",
    "UpdateManualResult",
    "UpdateRunAttrs",
    "UpdateRunArgs",
    "UpdateRunResult",
]


@model
class UpdateConfigSafeEntry:
    id: int = Field(description="Unique identifier for the update configuration.")
    autocheck: bool = Field(description="Automatically check and download updates every night.")
    profile: str | None = Field(description="Update profile used for the system.")


@model
class UpdateEntry(UpdateConfigSafeEntry):
    profile: str = Field(description="Update profile used for the system.")


@model(update=True, omit=("id",))
class UpdateUpdate(UpdateEntry):
    pass


@model
class UpdateUpdateArgs:
    data: UpdateUpdate = Field(description="Updated configuration for system update settings.")


@model
class UpdateUpdateResult:
    result: UpdateEntry = Field(description="The updated system update configuration.")


@model
class UpdateProfileChoice:
    name: str = Field(description="Profile name.")
    footnote: Multiline[str] = Field(description="Profile footnote.")
    description: Multiline[LongString] = Field(description="Profile description.")
    available: bool = Field(description="Whether profile is available for selection.")


@model
class UpdateProfileChoicesArgs:
    pass


@model
class UpdateProfileChoicesResult:
    result: dict[str, UpdateProfileChoice] = Field(
        description="Object of available update profiles with their configuration details.",
    )


@model
class UpdateStatusArgs:
    pass


@model
class UpdateStatusCurrentVersion:
    train: str = Field(description="Train name.")
    profile: str = Field(description="Update profile assigned for the version.")
    matches_profile: bool = Field(
        description="Whether the system version running matches the configured update profile.",
    )


@model
class UpdateStatusNewVersion:
    version: str = Field(description="Newly available version number.")
    manifest: dict = Field(description="Object containing detailed version information and metadata.")
    release_notes: Multiline[LongString] | None = Field(description="Release notes.")
    release_notes_url: LongString = Field(description="Release notes URL.")


@model
class UpdateStatusStatus:
    current_version: UpdateStatusCurrentVersion = Field(description="Currently running system version information.")
    new_version: UpdateStatusNewVersion | None = Field(
        description="New system version information (or `null` if no new system version is available).",
    )


@model
class UpdateStatusError:
    errname: str = Field(description="Error code (i.e. ENONET).")
    reason: Multiline[LongString] = Field(description="Error text.")


@model
class UpdateDownloadProgress:
    percent: float = Field(description="Download completion percentage (0.0 to 100.0).")
    description: Multiline[LongString] = Field(
        description="Human-readable description of the current download activity.",
    )
    version: str = Field(description="Version number being downloaded.")


UpdateStatusCode = Literal["NORMAL", "ERROR"]


@model
class UpdateStatus:
    code: UpdateStatusCode = Field(
        description=(
            "Status code:\n"
            "* NORMAL - normal status, see `status` dictionary for details.\n"
            "* ERROR - an error occurred, see `error` for details."
        ),
    )
    status: UpdateStatusStatus | None = Field(
        description="Detailed update status information. `null` if code is ERROR.",
    )
    error: UpdateStatusError | None = Field(description="Error message if code is ERROR. `null` otherwise.")
    update_download_progress: UpdateDownloadProgress | None = Field(description="Current update download progress.")


@model
class UpdateStatusResult:
    result: UpdateStatus = Field(description="Current system update status and availability information.")


@model
class UpdateStatusChangedEvent:
    status: UpdateStatus = Field(description="Updated system update status information.")


@model
class UpdateAvailableVersionsArgs:
    pass


@model
class UpdateAvailableVersionsResult:
    result: list[UpdateAvailableVersion] = Field(
        description="Array of available system update versions across all trains.",
    )


@model
class UpdateAvailableVersion:
    train: str = Field(description="Train that provides this version.")
    version: UpdateStatusNewVersion = Field(description="Detailed information about this available version.")


@model
class UpdateDownloadArgs:
    train: str | None = Field(
        default=None,
        description=(
            "Specifies the train from which to download the update. If both `train` and `version` are `null``, the most"
            " recent version that matches the currently selected update profile is used."
        ),
    )
    version: str | None = Field(
        default=None,
        description="Specific version to download. `null` to download the latest version from the specified train.",
    )


@model
class UpdateDownloadResult:
    result: bool = Field(description="Whether the update download was successfully initiated.")


@model
class UpdateFileOptions:
    resume: bool = Field(
        default=False,
        description=(
            "Should be set to `true` if a previous call to this method returned a `CallError` with `errno=EAGAIN` "
            "meaning that an upgrade can be performed with a warning and that warning is accepted. In that case, "
            "re-uploading the file is not necessary."
        ),
    )
    destination: str | None = Field(default=None, description="Create a temporary location by default.")


@model
class UpdateFileArgs:
    options: UpdateFileOptions = Field(
        default=UpdateFileOptions(),
        description="Options for controlling the manual update file upload process.",
    )


@model
class UpdateFileResult:
    result: None = Field(description="Returns `null` on successful update file upload and validation.")


@model
class UpdateManualOptions:
    dataset_name: str | None = Field(
        default=None,
        description="Name of the ZFS dataset to use for the new boot environment. `null` for automatic naming.",
    )
    resume: bool = Field(
        default=False,
        description=(
            "Should be set to `true` if a previous call to this method returned a `CallError` with `errno=EAGAIN` "
            "meaning that an upgrade can be performed with a warning and that warning is accepted."
        ),
    )
    cleanup: bool = Field(
        default=True,
        description=(
            "If set to `false`, the manual update file won't be removed on update success and newly created BE won't be"
            " removed on update failure (useful for debugging purposes)."
        ),
    )


@model
class UpdateManualArgs:
    path: str = Field(description="The absolute path to the update file.")
    options: UpdateManualOptions = Field(
        default=UpdateManualOptions(),
        description="Options for controlling the manual update process.",
    )


@model
class UpdateManualResult:
    result: None = Field(description="Returns `null` on successful manual update initiation.")


@model
class UpdateRunAttrs:
    dataset_name: str | None = Field(
        default=None,
        description="Name of the ZFS dataset to use for the new boot environment. `null` for automatic naming.",
    )
    resume: bool = Field(
        default=False,
        description=(
            "Should be set to `true` if a previous call to this method returned a `CallError` with `errno=EAGAIN` "
            "meaning that an upgrade can be performed with a warning and that warning is accepted. In that case, update"
            " process will be continued using an already downloaded file without performing any extra checks."
        ),
    )
    train: str | None = Field(
        default=None,
        description=(
            "Specifies the train from which to download the update. If both `train` and `version` are `null``, the most"
            " recent version that matches the currently selected update profile is used."
        ),
    )
    version: str | None = Field(
        default=None,
        description="Specific version to update to. `null` to use the latest version from the specified train.",
    )
    reboot: bool = Field(
        default=False,
        description="Whether to automatically reboot the system after applying the update.",
    )


@model
class UpdateRunArgs:
    attrs: UpdateRunAttrs = Field(
        default=UpdateRunAttrs(),
        description="Attributes controlling the system update execution process.",
    )


@model
class UpdateRunResult:
    result: Literal[True] = Field(description="Always returns true on successful update process initiation.")
