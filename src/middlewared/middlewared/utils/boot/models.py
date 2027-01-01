from typing import Literal

from middlewared.api.base import Field, model

# NOTE: These models back `private=True` api_methods (`boot.format`, `boot.update_initramfs`).
# `check_model_module` requires private-method models to live OUTSIDE `middlewared.api.*`, so they
# are defined here rather than in `api/v28_0_0/`. They live under `utils/boot/` (not the `boot`
# plugin package) so consumers can import them without triggering the plugin's heavy `__init__`.

__all__ = (
    "BootFormatOptions",
    "BootFormatArgs",
    "BootFormatResult",
    "BootUpdateInitramfsOptions",
    "BootUpdateInitramfsArgs",
    "BootUpdateInitramfsResult",
)


@model
class BootFormatOptions:
    size: int | None = Field(
        default=None,
        description="Size in bytes of the ZFS data partition. When `null`, the partition consumes the remaining space.",
    )
    legacy_schema: Literal["BIOS_ONLY", "EFI_ONLY", None] = Field(
        default=None,
        description="Legacy partition layout to reproduce on an existing disk, or `null` for the modern layout.",
    )


@model
class BootFormatArgs:
    dev: str = Field(description="Device name to format.")
    options: BootFormatOptions = Field(
        default_factory=BootFormatOptions, description="Options for the format operation."
    )


@model
class BootFormatResult:
    result: None = Field(description="Returns `null` when the device is successfully formatted.")


@model
class BootUpdateInitramfsOptions:
    force: bool = Field(
        default=False, description="When `true`, force a rebuild of the initramfs even if nothing changed."
    )


@model
class BootUpdateInitramfsArgs:
    options: BootUpdateInitramfsOptions = Field(
        default_factory=BootUpdateInitramfsOptions,
        description="Options for the initramfs update.",
    )


@model
class BootUpdateInitramfsResult:
    result: bool = Field(description="`true` if the initramfs was updated, `false` otherwise.")
