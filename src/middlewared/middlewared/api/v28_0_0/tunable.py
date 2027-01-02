from typing import Literal

from middlewared.api.base import Field, Multiline, model

__all__ = [
    "TunableCreate",
    "TunableEntry",
    "TunableUpdate",
    "TunableCreateArgs",
    "TunableCreateResult",
    "TunableDeleteArgs",
    "TunableDeleteResult",
    "TunableUpdateArgs",
    "TunableUpdateResult",
    "TunableTunableTypeChoices",
    "TunableTunableTypeChoicesArgs",
    "TunableTunableTypeChoicesResult",
]


@model
class TunableCreate:
    type: Literal["SYSCTL", "UDEV", "ZFS"] = Field(
        default="SYSCTL",
        description=(
            "* `SYSCTL`: `var` is a sysctl name (e.g. `kernel.watchdog`) and `value` is its corresponding value (e.g. "
            "`0`).\n"
            "* `UDEV`: `var` is a udev rules file name (e.g. `10-disable-usb`, `.rules` suffix will be appended "
            'automatically) and `value` is its contents (e.g. `BUS=="usb", OPTIONS+="ignore_device"`).\n'
            "* `ZFS`: `var` is a ZFS kernel module parameter name (e.g. `zfs_dirty_data_max_max`) and `value` is its "
            "value (e.g. `783091712`)."
        ),
    )
    var: str = Field(description="Name or identifier of the system parameter to tune.")
    value: Multiline[str] = Field(description="Value to assign to the tunable parameter.")
    comment: Multiline[str] = Field(
        default="",
        description="Optional descriptive comment explaining the purpose of this tunable.",
    )
    enabled: bool = Field(default=True, description="Whether this tunable is active and should be applied.")
    update_initramfs: bool = Field(
        default=True,
        description=(
            "If `false`, then initramfs will not be updated after creating a ZFS tunable and you will need to run "
            "`system boot update_initramfs` manually."
        ),
    )


@model(omit=("update_initramfs",))
class TunableEntry(TunableCreate):
    id: int = Field(description="Unique identifier for the tunable configuration.")
    orig_value: Multiline[str] = Field(
        description="Original system value of the parameter before this tunable was applied.",
    )


@model
class TunableTunableTypeChoices:
    SYSCTL: Literal["SYSCTL"] = Field(description="System control parameters that affect kernel behavior.")
    UDEV: Literal["UDEV"] = Field(description="Device management rules for hardware detection and configuration.")
    ZFS: Literal["ZFS"] = Field(description="ZFS filesystem kernel module parameters.")


@model(update=True, omit=("type", "var"))
class TunableUpdate(TunableCreate):
    pass


@model
class TunableCreateArgs:
    data: TunableCreate = Field(description="Configuration for creating a new system tunable.")


@model
class TunableCreateResult:
    result: TunableEntry = Field(description="The newly created tunable configuration.")


@model
class TunableDeleteArgs:
    id: int = Field(description="ID of the tunable to delete.")


@model
class TunableDeleteResult:
    result: None = Field(description="Returns `null` on successful tunable deletion.")


@model
class TunableTunableTypeChoicesArgs:
    pass


@model
class TunableTunableTypeChoicesResult:
    result: TunableTunableTypeChoices = Field(description="Available tunable types with their identifiers.")


@model
class TunableUpdateArgs:
    id: int = Field(description="ID of the tunable to update.")
    data: TunableUpdate = Field(description="Updated configuration for the tunable.")


@model
class TunableUpdateResult:
    result: TunableEntry = Field(description="The updated tunable configuration.")
