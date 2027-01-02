from typing import Any, Literal

from middlewared.api.base import (
    Field,
    SnapshotNameSchema,
    TimeString,
    model,
)

from .common import CronModel

__all__ = [
    "PoolSnapshotTaskDBEntry",
    "PeriodicSnapshotTaskEntry",
    "PeriodicSnapshotTaskCreateArgs",
    "PeriodicSnapshotTaskCreateResult",
    "PeriodicSnapshotTaskUpdateArgs",
    "PeriodicSnapshotTaskUpdateResult",
    "PeriodicSnapshotTaskDeleteArgs",
    "PeriodicSnapshotTaskDeleteResult",
    "PeriodicSnapshotTaskMaxCountArgs",
    "PeriodicSnapshotTaskMaxCountResult",
    "PeriodicSnapshotTaskMaxTotalCountArgs",
    "PeriodicSnapshotTaskMaxTotalCountResult",
    "PeriodicSnapshotTaskRunArgs",
    "PeriodicSnapshotTaskRunResult",
    "PeriodicSnapshotTaskUpdateWillChangeRetentionForArgs",
    "PeriodicSnapshotTaskUpdateWillChangeRetentionForResult",
    "PeriodicSnapshotTaskDeleteWillChangeRetentionForArgs",
    "PeriodicSnapshotTaskDeleteWillChangeRetentionForResult",
    "PoolSnapshotTaskCreate",
    "PoolSnapshotTaskUpdate",
    "PoolSnapshotTaskDeleteOptions",
    "PoolSnapshotTaskUpdateWillChangeRetentionFor",
]


@model
class PoolSnapshotTaskCron(CronModel):
    minute: str = Field(default="00", description="Minute when snapshots should be taken (cron format).")
    begin: TimeString = Field(default="00:00", description="Start time of the window when snapshots can be taken.")
    end: TimeString = Field(default="23:59", description="End time of the window when snapshots can be taken.")


@model
class PeriodicSnapshotTaskEntry:
    id: int = Field(description="Unique identifier for the periodic snapshot task.")
    dataset: str = Field(description="The dataset to take snapshots of.")
    recursive: bool = Field(default=False, description="Whether to recursively snapshot child datasets.")
    lifetime_value: int = Field(
        default=2,
        ge=1,
        description="Number of time units to retain snapshots. `lifetime_unit` gives the time unit.",
    )
    lifetime_unit: Literal["HOUR", "DAY", "WEEK", "MONTH", "YEAR"] = Field(
        default="WEEK",
        description="Unit of time for snapshot retention.",
    )
    enabled: bool = Field(default=True, description="Whether this periodic snapshot task is enabled.")
    exclude: list[str] = Field(default=[], description="Array of dataset patterns to exclude from recursive snapshots.")
    naming_schema: SnapshotNameSchema = Field(
        default="auto-%Y-%m-%d_%H-%M",
        description=(
            "Naming pattern for generated snapshots using strftime format. Must contain `%Y`, `%m`, `%d`, `%H`, and "
            "`%M` (unless `%s` is used)."
        ),
    )
    allow_empty: bool = Field(default=True, description="Whether to take snapshots even if no data has changed.")
    schedule: PoolSnapshotTaskCron = Field(
        default_factory=PoolSnapshotTaskCron,
        description="Cron schedule for when snapshots should be taken.",
    )
    vmware_sync: bool = Field(description="Whether VMware VMs are synced before taking snapshots.")
    state: Any = Field(description="Detailed state information for the task.")


@model(omit=("vmware_sync",))
class PoolSnapshotTaskDBEntry(PeriodicSnapshotTaskEntry):
    state: str


@model(omit=("id", "vmware_sync", "state"))
class PoolSnapshotTaskCreate(PeriodicSnapshotTaskEntry):
    pass


@model(update=True)
class PoolSnapshotTaskUpdate(PoolSnapshotTaskCreate):
    fixate_removal_date: bool = Field(
        description="Whether to fix the removal date of existing snapshots when retention settings change.",
    )


@model(update=True)
class PoolSnapshotTaskUpdateWillChangeRetentionFor(PoolSnapshotTaskCreate):
    pass


@model
class PoolSnapshotTaskDeleteOptions:
    fixate_removal_date: bool = Field(
        default=False,
        description="Whether to fix the removal date of existing snapshots when the task is deleted.",
    )


@model
class PeriodicSnapshotTaskCreateArgs:
    data: PoolSnapshotTaskCreate = Field(description="Configuration for the new periodic snapshot task.")


@model
class PeriodicSnapshotTaskCreateResult:
    result: PeriodicSnapshotTaskEntry = Field(description="The newly created periodic snapshot task configuration.")


@model
class PeriodicSnapshotTaskUpdateArgs:
    id: int = Field(description="ID of the periodic snapshot task to update.")
    data: PoolSnapshotTaskUpdate = Field(description="Updated configuration for the periodic snapshot task.")


@model
class PeriodicSnapshotTaskUpdateResult:
    result: PeriodicSnapshotTaskEntry = Field(description="The updated periodic snapshot task configuration.")


@model
class PeriodicSnapshotTaskDeleteArgs:
    id: int = Field(description="ID of the periodic snapshot task to delete.")
    options: PoolSnapshotTaskDeleteOptions = Field(
        default_factory=PoolSnapshotTaskDeleteOptions,
        description="Options for controlling task deletion behavior.",
    )


@model
class PeriodicSnapshotTaskDeleteResult:
    result: Literal[True] = Field(description="Indicates successful deletion of the periodic snapshot task.")


@model
class PeriodicSnapshotTaskMaxCountArgs:
    pass


@model
class PeriodicSnapshotTaskMaxCountResult:
    result: int = Field(description="Maximum number of periodic snapshot tasks allowed.")


@model
class PeriodicSnapshotTaskMaxTotalCountArgs:
    pass


@model
class PeriodicSnapshotTaskMaxTotalCountResult:
    result: int = Field(description="Maximum total number of snapshots allowed across all tasks.")


@model
class PeriodicSnapshotTaskRunArgs:
    id: int = Field(description="ID of the periodic snapshot task to run immediately.")


@model
class PeriodicSnapshotTaskRunResult:
    result: None = Field(description="Returns `null` on successful task execution.")


@model
class PeriodicSnapshotTaskUpdateWillChangeRetentionForArgs:
    id: int = Field(description="ID of the periodic snapshot task to analyze.")
    data: PoolSnapshotTaskUpdateWillChangeRetentionFor = Field(description="Proposed configuration changes to analyze.")


@model
class PeriodicSnapshotTaskUpdateWillChangeRetentionForResult:
    result: dict[str, list[str]] = Field(
        description="Object mapping retention change types to arrays of affected snapshot names.",
    )


@model
class PeriodicSnapshotTaskDeleteWillChangeRetentionForArgs:
    id: int = Field(description="ID of the periodic snapshot task to analyze for deletion impact.")


@model
class PeriodicSnapshotTaskDeleteWillChangeRetentionForResult:
    result: dict[str, list[str]] = Field(
        description=(
            "Object mapping retention change types to arrays of snapshots that would be affected by task deletion."
        ),
    )
