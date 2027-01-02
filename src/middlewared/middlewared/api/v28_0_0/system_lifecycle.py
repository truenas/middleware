from typing import Literal

from middlewared.api.base import Field, NonEmptyString, model

__all__ = [
    "SystemBootIdArgs",
    "SystemBootIdResult",
    "SystemReadyArgs",
    "SystemReadyResult",
    "SystemRebootArgs",
    "SystemRebootResult",
    "SystemShutdownArgs",
    "SystemShutdownResult",
    "SystemStateArgs",
    "SystemStateResult",
    "SystemReadyAddedEvent",
    "SystemRebootAddedEvent",
    "SystemShutdownAddedEvent",
]


@model
class SystemBootIdArgs:
    pass


@model
class SystemBootIdResult:
    result: str = Field(description="Unique identifier for the current system boot session.")


@model
class SystemReadyArgs:
    pass


@model
class SystemReadyResult:
    result: bool = Field(description="Whether the system has completed startup and is ready for use.")


@model
class SystemRebootOptions:
    delay: int | None = Field(
        default=None,
        description="Delay in seconds before rebooting. `null` for immediate reboot.",
    )


@model
class SystemRebootArgs:
    reason: NonEmptyString = Field(description="Reason for the system reboot.")
    options: SystemRebootOptions = Field(
        default_factory=SystemRebootOptions,
        description="Options for controlling the reboot process.",
    )


@model
class SystemRebootResult:
    result: None = Field(description="Returns `null` on successful reboot initiation.")


@model
class SystemShutdownOptions:
    delay: int | None = Field(
        default=None,
        description="Delay in seconds before shutting down. `null` for immediate shutdown.",
    )


@model
class SystemShutdownArgs:
    reason: NonEmptyString = Field(description="Reason for the system shutdown.")
    options: SystemShutdownOptions = Field(
        default_factory=SystemShutdownOptions,
        description="Options for controlling the shutdown process.",
    )


@model
class SystemShutdownResult:
    result: None = Field(description="Returns `null` on successful shutdown initiation.")


@model
class SystemStateArgs:
    pass


@model
class SystemStateResult:
    result: Literal["BOOTING", "READY", "SHUTTING_DOWN"] = Field(
        description="Current system state indicating boot status or shutdown process.",
    )


@model
class SystemReadyAddedEvent:
    pass


@model
class SystemRebootAddedEvent:
    fields: "SystemRebootAddedEventFields" = Field(description="Event fields.")


@model
class SystemRebootAddedEventFields:
    reason: str = Field(description="Reason for the system reboot.")


@model
class SystemShutdownAddedEvent:
    pass
