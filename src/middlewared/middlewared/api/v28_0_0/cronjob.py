from typing import Literal

from middlewared.api.base import Field, Multiline, model

from .common import CronModel

__all__ = [
    "CronJobEntry",
    "CronJobCreateArgs",
    "CronJobCreateResult",
    "CronJobUpdateArgs",
    "CronJobUpdateResult",
    "CronJobDeleteArgs",
    "CronJobDeleteResult",
    "CronJobRunArgs",
    "CronJobRunResult",
    "CronJobCreate",
    "CronJobUpdate",
    "CronJobSchedule",
]


@model
class CronJobSchedule(CronModel):
    minute: str = Field(default="00", description='"00" - "59".')


@model
class CronJobCreate:
    enabled: bool = Field(default=True, description="Whether the cron job is active and will be executed.")
    stderr: bool = Field(
        default=False,
        description="Whether to IGNORE standard error (if `false`, it will be added to email).",
    )
    stdout: bool = Field(
        default=True,
        description="Whether to IGNORE standard output (if `false`, it will be added to email).",
    )
    schedule: CronJobSchedule = Field(
        default=CronJobSchedule(),
        description="Cron schedule configuration for when the job runs.",
    )
    command: str = Field(description="Shell command or script to execute.")
    description: Multiline[str] = Field(
        default="",
        description="Human-readable description of what this cron job does.",
    )
    user: str = Field(description="System user account to run the command as.")


@model
class CronJobEntry(CronJobCreate):
    id: int = Field(description="Unique identifier for the cron job.")


@model(update=True)
class CronJobUpdate(CronJobCreate):
    pass


@model
class CronJobCreateArgs:
    data: CronJobCreate = Field(description="Cron job configuration data for the new job.")


@model
class CronJobCreateResult:
    result: CronJobEntry = Field(description="The created cron job configuration.")


@model
class CronJobUpdateArgs:
    id: int = Field(description="ID of the cron job to update.")
    data: CronJobUpdate = Field(description="Updated cron job configuration data.")


@model
class CronJobUpdateResult:
    result: CronJobEntry = Field(description="The updated cron job configuration.")


@model
class CronJobDeleteArgs:
    id: int = Field(description="ID of the cron job to delete.")


@model
class CronJobDeleteResult:
    result: Literal[True] = Field(description="Returns `true` when the cron job is successfully deleted.")


@model
class CronJobRunArgs:
    id: int = Field(description="ID of the cron job to run immediately.")
    skip_disabled: bool = Field(default=False, description="Whether to skip execution if the cron job is disabled.")


@model
class CronJobRunResult:
    result: None = Field(description="Returns `null` when the cron job is successfully started.")
