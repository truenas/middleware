from datetime import datetime

from middlewared.api.base import Field, NonEmptyString, model

__all__ = [
    "BootEnvironmentEntry",
    "BootEnvironmentActivate",
    "BootEnvironmentActivateArgs",
    "BootEnvironmentActivateResult",
    "BootEnvironmentClone",
    "BootEnvironmentCloneArgs",
    "BootEnvironmentCloneResult",
    "BootEnvironmentDestroy",
    "BootEnvironmentDestroyArgs",
    "BootEnvironmentDestroyResult",
    "BootEnvironmentKeep",
    "BootEnvironmentKeepArgs",
    "BootEnvironmentKeepResult",
]


@model
class BootEnvironmentEntry:
    id: NonEmptyString = Field(description="The name of the boot environment referenced by the boot environment tool.")
    dataset: NonEmptyString = Field(description="The name of the zfs dataset that represents the boot environment.")
    active: bool = Field(description="This is the currently running boot environment.")
    activated: bool = Field(description="Use this boot environment on next boot.")
    created: datetime = Field(description="The date when the boot environment was created.")
    used_bytes: int = Field(description="The total amount of bytes used by the boot environment.")
    used: NonEmptyString = Field(description="The boot environment's used space in human readable format.")
    keep: bool = Field(
        description=(
            "When set to false, this makes the boot environment subject to automatic deletion if the TrueNAS updater "
            "needs space for an update. Otherwise, the updater will not delete this boot environment if it is set to "
            "true."
        ),
    )
    can_activate: bool = Field(description="The given boot environment may be activated.")


@model
class BootEnvironmentActivate:
    id: NonEmptyString = Field(description="Name of the boot environment to activate for next boot.")


@model
class BootEnvironmentActivateArgs:
    boot_environment_activate: BootEnvironmentActivate = Field(description="Boot environment activate parameters.")


@model
class BootEnvironmentActivateResult:
    result: BootEnvironmentEntry = Field(description="The activated boot environment configuration.")


@model
class BootEnvironmentClone:
    id: NonEmptyString = Field(description="Name of the existing boot environment to clone from.")
    target: NonEmptyString = Field(description="Name for the new cloned boot environment.")


@model
class BootEnvironmentCloneArgs:
    boot_environment_clone: BootEnvironmentClone = Field(description="Boot environment clone parameters.")


@model
class BootEnvironmentCloneResult:
    result: BootEnvironmentEntry = Field(description="The newly created cloned boot environment.")


@model
class BootEnvironmentDestroy:
    id: NonEmptyString = Field(description="Name of the boot environment to destroy.")


@model
class BootEnvironmentDestroyArgs:
    boot_environment_destroy: BootEnvironmentDestroy = Field(description="Boot environment destroy parameters.")


@model
class BootEnvironmentDestroyResult:
    result: None = Field(description="Returns `null` when the boot environment is successfully destroyed.")


@model
class BootEnvironmentKeep:
    id: NonEmptyString = Field(description="Name of the boot environment to modify.")
    value: bool = Field(description="Whether to protect this boot environment from automatic deletion.")


@model
class BootEnvironmentKeepArgs:
    boot_environment_destroy: BootEnvironmentKeep = Field(description="Boot environment keep parameters.")


@model
class BootEnvironmentKeepResult:
    result: BootEnvironmentEntry = Field(description="The updated boot environment with modified keep setting.")
