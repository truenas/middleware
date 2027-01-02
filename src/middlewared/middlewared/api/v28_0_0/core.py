from datetime import datetime
from typing import Any, Literal

from middlewared.api.base import (
    Field,
    LongString,
    Multiline,
    model,
    single_argument_args,
    single_argument_result,
)

__all__ = [
    "CoreGetServicesArgs",
    "CoreGetServicesResult",
    "CoreGetMethodsArgs",
    "CoreGetMethodsResult",
    "CoreGetJobsItem",
    "CoreGetJobsAddedEvent",
    "CoreGetJobsChangedEvent",
    "CoreResizeShellArgs",
    "CoreResizeShellResult",
    "CoreJobDownloadLogsArgs",
    "CoreJobDownloadLogsResult",
    "CoreJobWaitArgs",
    "CoreJobWaitResult",
    "CoreJobAbortArgs",
    "CoreJobAbortResult",
    "CorePingArgs",
    "CorePingResult",
    "CorePingRemoteArgs",
    "CorePingRemoteResult",
    "CoreArpArgs",
    "CoreArpResult",
    "CoreDownloadArgs",
    "CoreDownloadResult",
    "CoreBulkArgs",
    "CoreBulkResult",
    "CoreSetOptionsArgs",
    "CoreSetOptionsResult",
    "CoreSubscribeArgs",
    "CoreSubscribeResult",
    "CoreUnsubscribeArgs",
    "CoreUnsubscribeResult",
]


@model
class CoreGetServicesArgs:
    target: Literal["WS", "CLI", "REST"] = Field(
        default="WS",
        description=(
            "Target interface to get services for.\n\n`WS` for WebSocket, `CLI` for command line, `REST` for HTTP API."
        ),
    )


@model
class CoreGetServicesResult:
    result: dict[str, Any] = Field(
        description="Object mapping service names to their configuration and available methods.",
    )


@model
class CoreGetMethodsArgs:
    service: str | None = Field(default=None, description="Filters the result for a single service.")
    target: Literal["WS", "CLI", "REST"] = Field(
        default="WS",
        description=(
            "Target interface to get methods for.\n\n`WS` for WebSocket, `CLI` for command line, `REST` for HTTP API."
        ),
    )


@model
class CoreGetMethodsResult:
    result: dict[str, Any] = Field(
        description="Object mapping method names to their signatures, documentation, and metadata.",
    )


@model
class CoreGetJobsItemProgress:
    percent: int | None = Field(description="Completion percentage of the job. `null` if not available.")
    description: Multiline[LongString] | None = Field(
        description="Human-readable description of the current progress. `null` if not available.",
    )
    extra: Any = Field(description="Additional progress information specific to the job type.")


@model
class CoreGetJobsItemExcInfo:
    repr: Multiline[LongString] | None = Field(
        description="String representation of the exception. `null` if no exception occurred.",
    )
    type: str | None = Field(description="Exception type name. `null` if no exception occurred.")
    errno: int | None = Field(description="System error number if applicable. `null` otherwise.")
    errname: str | None = Field(description="Error code (i.e. ENONET).")
    extra: Any = Field(description="Additional exception information.")


@model
class CoreGetJobsItemCredentials:
    type: str = Field(description="Authentication type used for the job.")
    data: dict = Field(description="Authentication data and credentials for the job.")


@model
class CoreGetJobsItem:
    id: int = Field(description="Unique identifier for this job.")
    message_ids: list = Field(description="Array of message IDs associated with this job.")
    method: str = Field(description="Name of the method/service being executed by this job.")
    arguments: list = Field(description="Array of arguments passed to the job method.")
    transient: bool = Field(description="Whether this is a temporary job that will be automatically cleaned up.")
    description: Multiline[LongString] | None = Field(
        description="Human-readable description of what this job does. `null` if not provided.",
    )
    abortable: bool = Field(description="Whether this job can be cancelled/aborted.")
    logs_path: str | None = Field(description="File system path to detailed job logs. `null` if no logs available.")
    logs_excerpt: Multiline[LongString] | None = Field(
        description="Brief excerpt from job logs for quick preview. `null` if no logs available.",
    )
    progress: CoreGetJobsItemProgress = Field(description="Current progress information for the job.")
    result: Any = Field(description="The result data returned by the job upon successful completion.")
    result_encoding_error: Any = Field(description="Encoding error information if result serialization failed.")
    error: Multiline[LongString] | None = Field(
        description="Error message if the job failed. `null` if no error occurred.",
    )
    exception: Multiline[LongString] | None = Field(
        description="Exception details if the job encountered an exception. `null` if no exception occurred.",
    )
    exc_info: CoreGetJobsItemExcInfo | None = Field(
        description="Detailed exception information. `null` if no exception occurred.",
    )
    state: str = Field(
        examples=["WAITING", "RUNNING", "SUCCESS", "FAILED", "ABORTED"],
        description="Current execution state of the job.",
    )
    time_started: datetime | None = Field(
        description="Timestamp when the job started execution. `null` if not yet started.",
    )
    time_finished: datetime | None = Field(
        description="Timestamp when the job completed execution. `null` if still running or not started.",
    )
    credentials: CoreGetJobsItemCredentials | None = Field(
        description="Authentication credentials used for this job. `null` if no authentication required.",
    )


@model
class CoreGetJobsAddedEvent:
    id: int = Field(description="ID of the job that was added.")
    fields: CoreGetJobsItem = Field(description="Complete job information for the newly added job.")


@model
class CoreGetJobsChangedEvent:
    id: int = Field(description="ID of the job that was updated.")
    fields: CoreGetJobsItem = Field(description="Updated job information with changes.")


@model
class CoreResizeShellArgs:
    id: str = Field(description="Shell session identifier.")
    cols: int = Field(description="New terminal width in columns.")
    rows: int = Field(description="New terminal height in rows.")


@model
class CoreResizeShellResult:
    result: None = Field(description="Returns `null` when the shell is successfully resized.")


@model
class CoreJobDownloadLogsArgs:
    id: int = Field(description="ID of the job to download logs for.")
    filename: str = Field(description="Filename for the downloaded log file.")
    buffered: bool = Field(default=False, description="Whether to buffer the entire log file before download.")


@model
class CoreJobDownloadLogsResult:
    result: str = Field(description="URL for downloading the job log file.")


@model
class CoreJobWaitArgs:
    id: int = Field(description="ID of the job to wait for completion.")


@model
class CoreJobWaitResult:
    result: Any = Field(description="The result data returned by the completed job.")


@model
class CoreJobAbortArgs:
    id: int = Field(description="ID of the job to abort.")


@model
class CoreJobAbortResult:
    result: None = Field(description="Returns `null` when the job is successfully aborted.")


@model
class CorePingArgs:
    pass


@model
class CorePingResult:
    result: Literal["pong"] = Field(description="Always returns `pong` to confirm system responsiveness.")


@single_argument_args("options")
@model
class CorePingRemoteArgs:
    type: Literal["ICMP", "ICMPV4", "ICMPV6"] = Field(
        default="ICMP",
        description=(
            "Ping protocol type to use.\n"
            "\n"
            "* `ICMP`: Auto-detect IPv4 or IPv6 based on hostname\n"
            "* `ICMPV4`: Force IPv4 ping\n"
            "* `ICMPV6`: Force IPv6 ping"
        ),
    )
    hostname: str = Field(description="Target hostname or IP address to ping.")
    timeout: int = Field(default=4, ge=1, le=60, description="Timeout in seconds for each ping attempt.")
    count: int | None = Field(default=None, description="Number of ping packets to send or `null` for default.")
    interface: str | None = Field(
        default=None,
        description="Network interface to use for pinging or `null` for default.",
    )
    interval: str | None = Field(default=None, description="Interval between ping packets or `null` for default.")


@model
class CorePingRemoteResult:
    result: bool = Field(description="Returns `true` if the remote host responded to ping, `false` otherwise.")


@single_argument_args("options")
@model
class CoreArpArgs:
    ip: str | None = Field(default=None, description="IP address to look up in ARP table or `null` for all entries.")
    interface: str | None = Field(default=None, description="Network interface to query or `null` for all interfaces.")


@model
class CoreArpResult:
    result: dict[str, str] = Field(description="Object mapping IP addresses to MAC addresses from the ARP table.")


@model
class CoreDownloadArgs:
    method: str = Field(examples=["config.save"], description="Name of the job method to execute.")
    args: list = Field(description="Arguments to pass to the job method.")
    filename: str = Field(
        examples=["system-config-backup.db"],
        description="Suggested filename for the downloaded file. Sets the `Content-Disposition` header.",
    )
    buffered: bool = Field(
        default=False,
        description=(
            "Whether to buffer the job's output.\n"
            "\n"
            "* `false` (default): Job starts writing immediately to the download stream. The job blocks until the "
            "client downloads the data or 60 seconds elapses. Use for large files or streaming data.\n"
            "* `true`: Job output is buffered in RAM until completion, then made available for download. The download "
            "URL remains valid for 3600 seconds. Use for small files when you need to ensure the job completes before "
            "downloading."
        ),
    )


@model
class CoreDownloadResult:
    result: tuple[int, str] = Field(
        examples=[(86, "/_download/86?auth_token=9WIqYg4jAYEOGQ4g319Bkr64Oj8CZk1VACfyN68M7hgjGTdeSSgZjSf5lJEshS8M")],
        description=(
            "Array containing the job ID and download URL.\n"
            "\n"
            "* First element: Job ID that can be used with `core.get_jobs` to monitor progress\n"
            "* Second element: Download URL in the format `/_download/{job_id}?auth_token={token}`"
        ),
    )


@model
class CoreBulkArgs:
    method: str = Field(description="Method name to execute for each parameter set.")
    params: list[list] = Field(description="Array of parameter arrays, each representing one method call.")
    description: Multiline[str] | None = Field(
        default=None,
        description='Format string for job progress (e.g. "Deleting snapshot {0[dataset]}@{0[name]}").',
    )


@model
class CoreBulkResultItem:
    job_id: int | None = Field(description="Job ID for this bulk operation item or `null` if it failed to start.")
    error: Multiline[LongString] | None = Field(description="Error message if this item failed or `null` on success.")
    result: Any = Field(description="Result data returned by this bulk operation item.")


@model
class CoreBulkResult:
    result: list[CoreBulkResultItem] = Field(description="Array of results for each bulk operation item.")


# A client of a newer version might set more options than we support
@model(update=True, unknown="ignore")
class CoreOptions:
    legacy_jobs: bool = Field(description="Whether to enable legacy job behavior for backward compatibility.")
    private_methods: bool = Field(description="Whether to expose private methods in API introspection.")
    py_exceptions: bool = Field(description="Whether to include Python exception details in error responses.")


@model
class CoreSetOptionsArgs:
    options: CoreOptions = Field(description="Core system options to update.")


@model
class CoreSetOptionsResult:
    result: CoreOptions = Field(description="The updated core system options.")


@model
class CoreSubscribeArgs:
    event: str = Field(description="Event name to subscribe to for real-time updates.")


CoreSubscribeResult = single_argument_result(str, "CoreSubscribeResult")


@model
class CoreUnsubscribeArgs:
    id_: str = Field(description="Subscription ID to cancel.")


CoreUnsubscribeResult = single_argument_result(None, "CoreUnsubscribeResult")
