from middlewared.api.base import Field, Multiline, PositiveInt, model

from .pool import PoolEntry

__all__ = [
    "BootGetDisksArgs",
    "BootGetDisksResult",
    "BootAttachArgs",
    "BootAttachOptions",
    "BootAttachResult",
    "BootDetachArgs",
    "BootDetachResult",
    "BootReplaceArgs",
    "BootReplaceResult",
    "BootScrubArgs",
    "BootScrubResult",
    "BootSetScrubIntervalArgs",
    "BootSetScrubIntervalResult",
    "BootGetState",
    "BootGetStateArgs",
    "BootGetStateResult",
]


@model
class BootAttachOptions:
    expand: bool = Field(
        default=False,
        description=(
            "When `true`, size the new disk's partition to the maximum available space. When `false`, size it to "
            "match the existing boot pool partition to avoid a size mismatch if a disk later fails."
        ),
    )


@model(omit=("id", "guid"))
class BootGetState(PoolEntry):
    pass


@model
class BootAttachArgs:
    dev: str = Field(description="Device name or path to attach to the boot pool.")
    options: BootAttachOptions = Field(
        default_factory=BootAttachOptions,
        description="Options for the attach operation.",
    )


@model
class BootAttachResult:
    result: None = Field(description="Returns `null` when the disk is successfully attached to the boot pool.")


@model
class BootDetachArgs:
    dev: str = Field(description="Device name or path to detach from the boot pool.")


@model
class BootDetachResult:
    result: None = Field(description="Returns `null` when the disk is successfully detached from the boot pool.")


@model
class BootGetDisksArgs:
    pass


@model
class BootGetDisksResult:
    result: list[str] = Field(description="Array of disk device names that are part of the boot pool.")


@model
class BootGetStateArgs:
    pass


@model
class BootGetStateResult:
    result: BootGetState = Field(description="Current state and configuration of the boot pool.")


@model
class BootReplaceArgs:
    label: Multiline[str] = Field(description="Label of the disk in the boot pool to replace.")
    dev: str = Field(description="Device name or path of the replacement disk.")


@model
class BootReplaceResult:
    result: None = Field(description="Returns `null` when the disk replacement is successfully initiated.")


@model
class BootScrubArgs:
    pass


@model
class BootScrubResult:
    result: None = Field(description="Returns `null` when the boot pool scrub is successfully started.")


@model
class BootSetScrubIntervalArgs:
    interval: PositiveInt = Field(description="Scrub interval in days (must be a positive integer).")


@model
class BootSetScrubIntervalResult:
    result: PositiveInt = Field(description="The updated scrub interval in days.")
