from datetime import datetime
from typing import Annotated, Literal

from middlewared.api.base import (
    MAX_SCRUB_THRESHOLD,
    Field,
    Limits,
    Multiline,
    PositiveInt,
    model,
)

from .common import CronModel

__all__ = [
    "PoolScrubEntry",
    "PoolScrubCreateArgs",
    "PoolScrubCreateResult",
    "PoolScrubUpdateArgs",
    "PoolScrubUpdateResult",
    "PoolScrubDeleteArgs",
    "PoolScrubDeleteResult",
    "PoolScrubScrubArgs",
    "PoolScrubScrubResult",
    "PoolScrubRunArgs",
    "PoolScrubRunResult",
    "PoolScanChangedEvent",
    "PoolScan",
]


@model
class PoolScrubCron(CronModel):
    minute: str = Field(default="00", description="Minute when the scrub should run (cron format).")
    hour: str = Field(default="00", description="Hour when the scrub should run (cron format).")
    dow: str = Field(default="7", description="Day of week when the scrub should run (cron format, 7=Sunday).")


@model
class PoolScrubEntry:
    pool: PositiveInt = Field(description="ID of the pool to scrub.")
    threshold: Annotated[int, Limits(ge=0, le=MAX_SCRUB_THRESHOLD)] = Field(
        default=35,
        description="Days before a scrub is due when a scrub should automatically start.",
    )
    description: Multiline[str] = Field(default="", description="Description or notes for this scrub schedule.")
    schedule: PoolScrubCron = Field(
        default_factory=PoolScrubCron,
        description="Cron schedule for when scrubs should run.",
    )
    enabled: bool = Field(default=True, description="Whether this scrub schedule is enabled.")
    id: int = Field(description="Unique identifier for the scrub schedule.")
    pool_name: str = Field(description="Name of the pool being scrubbed.")


@model(omit=("id", "pool_name"))
class PoolScrubCreate(PoolScrubEntry):
    pass


@model(update=True)
class PoolScrubUpdate(PoolScrubCreate):
    pass


@model
class PoolScrubCreateArgs:
    data: PoolScrubCreate = Field(description="Configuration for the new scrub schedule.")


@model
class PoolScrubCreateResult:
    result: PoolScrubEntry = Field(description="The newly created scrub schedule configuration.")


@model
class PoolScrubUpdateArgs:
    id_: int = Field(description="ID of the scrub schedule to update.")
    data: PoolScrubUpdate = Field(description="Updated configuration for the scrub schedule.")


@model
class PoolScrubUpdateResult:
    result: PoolScrubEntry = Field(description="The updated scrub schedule configuration.")


@model
class PoolScrubDeleteArgs:
    id_: int = Field(description="ID of the scrub schedule to delete.")


@model
class PoolScrubDeleteResult:
    result: Literal[True] = Field(description="Indicates successful deletion of the scrub schedule.")


@model
class PoolScrubScrubArgs:
    name: str = Field(description="Name of the pool to perform scrub action on.")
    action: Literal["START", "STOP", "PAUSE"] = Field(
        default="START",
        description="The scrub action to perform on the pool.",
    )


@model
class PoolScrubScrubResult:
    result: None = Field(description="Returns `null` on successful scrub action.")


@model
class PoolScrubRunArgs:
    name: str = Field(description="Name of the pool to run scrub on.")
    threshold: int = Field(
        default=35,
        le=MAX_SCRUB_THRESHOLD,
        description="Days before a scrub is due when the scrub should start.",
    )


@model
class PoolScrubRunResult:
    result: None = Field(description="Returns `null` on successful scrub start.")


@model
class PoolScan:
    function: Literal["RESILVER", "SCRUB"] = Field(description="Type of ZFS pool scan.")
    state: Literal["SCANNING", "FINISHED", "CANCELED"] = Field(description="Current lifecycle state of the scan.")
    start_time: datetime = Field(description="Scan start time.")
    end_time: datetime | None = Field(description="Scan end time (`null` while the scan is still running).")
    percentage: float = Field(description="Scan progress (between 0 and 100%).")
    bytes_to_process: int = Field(description="Total bytes located by scanner.")
    bytes_processed: int = Field(description="Total bytes to scan.")
    bytes_issued: int = Field(description="Issued bytes per scan pass.")
    pause: datetime | None = Field(description="Pause time of a scrub pass (`null` if the scan is not paused).")
    errors: int = Field(description="Number of scan errors.")
    total_secs_left: int | None = Field(description="Number of seconds left (`null` if the scan is not running).")


@model
class PoolScanChangedEvent:
    fields: "PoolScanChangedEventFields" = Field(description="Event fields.")


@model
class PoolScanChangedEventFields:
    name: str = Field(description="Pool name.")
    scan: PoolScan = Field(description="Scan information.")
