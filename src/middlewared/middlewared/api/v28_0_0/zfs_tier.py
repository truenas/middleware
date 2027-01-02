from typing import Annotated, Literal

from middlewared.api.base import (
    Field,
    Limits,
    Multiline,
    NonEmptyString,
    model,
    query_result,
    single_argument_args,
)

from .common import QueryFilters, QueryOptions, StorageTier

__all__ = [
    "ZfsTierEntry",
    "ZfsTierUpdateArgs",
    "ZfsTierUpdateResult",
    "ZfsTierRewriteJobStats",
    "ZfsTierRewriteJobEntry",
    "ZfsTierRewriteJobStatusEntry",
    "ZfsTierRewriteJobQueryEventSourceArgs",
    "ZfsTierRewriteJobQueryEventSourceEvent",
    "ZfsTierRewriteJobStatusEventSourceArgs",
    "ZfsTierRewriteJobStatusEventSourceEvent",
    "ZfsTierRewriteJobCreateArgs",
    "ZfsTierRewriteJobCreateResult",
    "ZfsTierRewriteJobCancelArgs",
    "ZfsTierRewriteJobCancelResult",
    "ZfsTierRewriteJobQueryArgs",
    "ZfsTierRewriteJobQueryResult",
    "ZfsTierRewriteJobRecoverArgs",
    "ZfsTierRewriteJobRecoverResult",
    "ZfsTierRewriteJobStatusArgs",
    "ZfsTierRewriteJobStatusResult",
    "ZfsTierRewriteJobFailureError",
    "ZfsTierRewriteJobFailureEntry",
    "ZfsTierRewriteJobFailuresArgs",
    "ZfsTierRewriteJobFailuresResult",
    "TierInfo",
    "ZfsTierDatasetSetTierArgs",
    "ZfsTierDatasetSetTierResult",
]

TierRewriteJobStatus = Literal["COMPLETE", "RUNNING", "QUEUED", "CANCELLED", "STOPPED", "ERROR"]


@model
class ZfsTierEntry:
    id: int = Field(description="Placeholder identifier. Not used; there is only one configuration instance.")
    enabled: bool = Field(description="Whether the ZFS tier service is enabled.")
    max_concurrent_jobs: Annotated[int, Limits(ge=1, le=10)] = Field(
        description=(
            "Maximum number of rewrite jobs that execute simultaneously. Jobs submitted beyond this limit are held in a"
            " QUEUED state until a slot becomes available (1-10)."
        ),
    )
    max_used_percentage: Annotated[int, Limits(ge=70, le=95)] = Field(
        description="Abort rewrites when filesystem usage reaches this percentage threshold (70-95).",
    )
    special_class_metadata_reserve_pct: Annotated[int, Limits(ge=10, le=30)] = Field(
        description=(
            "Percentage of PERFORMANCE tier space reserved for metadata. Metadata is always written to the PERFORMANCE "
            "tier, but data is only placed there while allocated space stays below `100 - "
            "special_class_metadata_reserve_pct` percent of total PERFORMANCE tier capacity. Beyond that threshold data"
            " falls back to the REGULAR tier. Corresponds to the ZFS kernel parameter "
            "`zfs_special_class_metadata_reserve_pct` (default: 25)."
        ),
    )


@single_argument_args("zfs_tier_update")
@model(update=True, omit=("id",))
class ZfsTierUpdateArgs(ZfsTierEntry):
    pass


@model
class ZfsTierUpdateResult:
    result: ZfsTierEntry = Field(description="The updated ZFS tier daemon configuration.")


@model
class ZfsTierRewriteJobStats:
    start_time: int = Field(
        description=(
            "Unix timestamp (seconds) when the current run started. Reset each time the job is resumed or recovered."
        ),
    )
    initial_time: int = Field(
        description="Unix timestamp (seconds) when the job was first created. Preserved across resumes.",
    )
    update_time: int = Field(description="Unix timestamp (seconds) of the most recent statistics update.")
    count_items: int = Field(description="Number of files processed in the current run. Reset to zero on each resume.")
    count_bytes: int = Field(description="Bytes processed in the current run. Reset to zero on each resume.")
    total_items: int = Field(description="Total number of files to process across the entire dataset.")
    total_bytes: int = Field(description="Total bytes to process across the entire dataset.")
    failures: int = Field(description="Cumulative count of files that failed rewriting across all runs of this job.")
    success: int = Field(description="Cumulative count of files successfully rewritten across all runs of this job.")
    parent: str = Field(
        description=(
            "Directory path of the file currently being processed. Also used as the resume checkpoint if the job is "
            "interrupted."
        ),
    )
    name: str = Field(description="Name of the file currently being processed.")


@model
class ZfsTierRewriteJobEntry:
    tier_job_id: NonEmptyString = Field(description="Rewrite job identifier in `dataset_name@job_uuid` format.")
    dataset_name: NonEmptyString = Field(description="ZFS dataset this job is operating on.")
    job_uuid: NonEmptyString = Field(description="Unique identifier for this rewrite job.")
    status: TierRewriteJobStatus = Field(
        description=(
            "Current lifecycle state of the job.\n"
            "\n"
            "* `COMPLETE` - All files in the dataset have been processed.\n"
            "* `RUNNING` - Job is actively processing files.\n"
            "* `QUEUED` - Job is waiting for a free execution slot (see `max_concurrent_jobs`).\n"
            "* `CANCELLED` - Job was stopped via `zfs_tier_job.cancel`. Not resumable.\n"
            "* `STOPPED` - Job was RUNNING but its process is no longer active (e.g. daemon restart). This state is "
            "computed on read and is never written to persistent storage.\n"
            "* `ERROR` - Job halted due to an unrecoverable error. Use `zfs_tier_job.recover` to retry failed files."
        ),
    )


@model
class TierInfo:
    tier_type: StorageTier = Field(description="Storage performance tier for this share.")
    tier_job: ZfsTierRewriteJobEntry | None = Field(
        default=None,
        description="Most recent rewrite job for this share's dataset, or `null` if no job history exists.",
    )


@model
class ZfsTierRewriteJobStatusEntry(ZfsTierRewriteJobEntry):
    stats: ZfsTierRewriteJobStats | None = Field(
        description="Progress statistics, or `null` if no statistics have been recorded yet.",
    )
    error: Multiline[str] | None = Field(
        description="Error message describing why the job entered `ERROR` state, otherwise `null`.",
    )


@model
class ZfsTierRewriteJobQueryEventSourceArgs:
    """No arguments — subscribes to all rewrite job lifecycle events."""


@model
class ZfsTierRewriteJobQueryEventSourceEvent:
    id: NonEmptyString = Field(description="Rewrite job identifier in `dataset_name@job_uuid` format.")
    result: ZfsTierRewriteJobEntry = Field(description="Current job entry reflecting the latest lifecycle state.")


@model
class ZfsTierRewriteJobStatusEventSourceArgs:
    tier_job_id: NonEmptyString = Field(
        description=(
            "Rewrite job to subscribe to, in `dataset_name@job_uuid` format. Receives updates whenever the job status "
            "or statistics change."
        ),
    )


@model
class ZfsTierRewriteJobStatusEventSourceEvent:
    result: ZfsTierRewriteJobStatusEntry = Field(
        description="Current status and statistics for the requested rewrite job.",
    )


@single_argument_args("zfs_tier_rewrite_job_create")
@model
class ZfsTierRewriteJobCreateArgs:
    dataset_name: NonEmptyString = Field(
        description=(
            "ZFS dataset to rewrite (e.g. `tank/data`). Only one job may exist per dataset at a time; creating a second"
            " returns an error."
        ),
    )


@model
class ZfsTierRewriteJobCreateResult:
    result: ZfsTierRewriteJobEntry = Field(description="The newly created rewrite job, initially in `QUEUED` state.")


@single_argument_args("zfs_tier_rewrite_job_cancel")
@model
class ZfsTierRewriteJobCancelArgs:
    tier_job_id: NonEmptyString = Field(description="Rewrite job to cancel, in `dataset_name@job_uuid` format.")


@model
class ZfsTierRewriteJobCancelResult:
    result: None = Field(description="Returns `null` when the job has been successfully cancelled.")


@single_argument_args("zfs_tier_rewrite_job_query")
@model
class ZfsTierRewriteJobQueryArgs:
    status: list[TierRewriteJobStatus] | None = Field(
        default=None,
        description="Limit results to jobs in the specified states. Pass `null` or omit to return all jobs.",
    )
    query_filters: QueryFilters = Field(
        api_name="query-filters",
        default=[],
        description="Additional filters to apply to the results.",
    )
    query_options: QueryOptions = Field(
        api_name="query-options",
        default=QueryOptions(),
        description="Options controlling sort order, pagination, and result format.",
    )


ZfsTierRewriteJobQueryResult = query_result(ZfsTierRewriteJobEntry, name="ZfsTierRewriteJobQueryResult")


@single_argument_args("zfs_tier_rewrite_job_recover")
@model
class ZfsTierRewriteJobRecoverArgs:
    tier_job_id: NonEmptyString = Field(
        description="Rewrite job to recover, in `dataset_name@job_uuid` format. The job must be in `ERROR` state.",
    )


@model
class ZfsTierRewriteJobRecoverResult:
    result: ZfsTierRewriteJobEntry = Field(
        description=(
            "The job after recovery is initiated. Status will be `RUNNING` if failed files remain to be retried, or "
            "`COMPLETE` if all previously failed files were retried successfully."
        ),
    )


@single_argument_args("zfs_tier_rewrite_job_status")
@model
class ZfsTierRewriteJobStatusArgs:
    tier_job_id: NonEmptyString = Field(description="Rewrite job to query, in `dataset_name@job_uuid` format.")


@model
class ZfsTierRewriteJobStatusResult:
    result: ZfsTierRewriteJobStatusEntry = Field(
        description="Current status and statistics for the requested rewrite job.",
    )


@model
class ZfsTierRewriteJobFailureError:
    errno: int = Field(description="Error number from the failed storage tier migration.")
    strerror: Multiline[str] = Field(description="Human-readable description of the error.")


@model
class ZfsTierRewriteJobFailureEntry:
    filename: str = Field(description="Name of the file that failed to migrate storage tier.")
    error: ZfsTierRewriteJobFailureError = Field(description="Error details for the failed storage tier migration.")
    path: str | None = Field(
        description=(
            "Absolute path of the file resolved via its file handle, or `null` if the file no longer exists on the "
            "filesystem."
        ),
    )


@single_argument_args("zfs_tier_rewrite_job_failures")
@model
class ZfsTierRewriteJobFailuresArgs:
    tier_job_id: NonEmptyString = Field(description="Rewrite job to query, in `dataset_name@job_uuid` format.")
    query_filters: QueryFilters = Field(
        api_name="query-filters",
        default=[],
        description="Additional filters to apply to the results.",
    )
    query_options: QueryOptions = Field(
        api_name="query-options",
        default=QueryOptions(),
        description="Options controlling sort order, pagination, and result format.",
    )


ZfsTierRewriteJobFailuresResult = query_result(
    ZfsTierRewriteJobFailureEntry,
    name="ZfsTierRewriteJobFailuresResult",
)


@single_argument_args("zfs_tier_dataset_set_tier")
@model
class ZfsTierDatasetSetTierArgs:
    dataset_name: NonEmptyString = Field(description="ZFS dataset to configure (e.g. `tank/data`).")
    tier_type: StorageTier = Field(description="Storage performance tier for this dataset.")
    move_existing_data: bool = Field(
        default=False,
        description=(
            "When `true`, immediately create a rewrite job to physically migrate existing data to match the new tier."
        ),
    )


@model
class ZfsTierDatasetSetTierResult:
    result: TierInfo = Field(
        description=(
            "Updated tier info for the dataset. If `move_existing_data` was `true`, `tier_job` will contain the newly "
            "created rewrite job."
        ),
    )
