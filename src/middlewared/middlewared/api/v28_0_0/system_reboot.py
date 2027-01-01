from middlewared.api.base import Field, model

__all__ = ["SystemRebootInfoArgs", "RebootInfo", "SystemRebootInfoResult", "SystemRebootInfoChangedEvent"]


@model
class SystemRebootInfoArgs:
    pass


@model
class RebootRequiredReason:
    code: str = Field(description="Code identifying the reason for required reboot.")
    reason: str = Field(description="Human-readable description of why a reboot is required.")


@model
class RebootInfo:
    boot_id: str = Field(description="Unique identifier for the current boot session.")
    reboot_required_reasons: list[RebootRequiredReason] = Field(
        description="Array of reasons why a system reboot is required.",
    )


@model
class SystemRebootInfoResult:
    result: RebootInfo = Field(description="Information about the current boot session and reboot requirements.")


@model
class SystemRebootInfoChangedEvent:
    id: None = Field(description="Always `null`.")
    fields: RebootInfo = Field(description="Event fields.")
