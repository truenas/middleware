from datetime import datetime
from typing import Literal

from middlewared.api.base import (
    UUID,
    Field,
    Multiline,
    model,
    query_result,
    single_argument_args,
)

from .common import QueryFilters, QueryOptions

__all__ = [
    "AuditEntry",
    "AuditDownloadReportArgs",
    "AuditDownloadReportResult",
    "AuditQueryArgs",
    "AuditQueryResult",
    "AuditExportArgs",
    "AuditExportResult",
    "AuditUpdateArgs",
    "AuditUpdateResult",
]

AuditService = Literal["MIDDLEWARE", "S3", "SMB", "SUDO", "SYSTEM"]


@model
class AuditEntrySpace:
    used: int = Field(description="Total space used by the audit dataset in bytes.")
    used_by_dataset: int = Field(
        description="Space used by the dataset itself (not including snapshots or reservations) in bytes.",
    )
    used_by_reservation: int = Field(description="Space reserved for the dataset in bytes.")
    used_by_snapshots: int = Field(description="Space used by snapshots of the audit dataset in bytes.")
    available: int = Field(description="Available space remaining for the audit dataset in bytes.")


@model
class AuditEntryEnabledServices:
    MIDDLEWARE: list = Field(description="Array of middleware audit event types that are enabled.")
    S3: list = Field(description="Array of S3 bucket names for which auditing is enabled.")
    SMB: list = Field(description="Array of SMB share names or audit event types that are enabled.")
    SUDO: list[str] = Field(description="Array of sudo commands or users that are being audited.")


@model
class AuditEntry:
    id: int = Field(description="Unique identifier for the audit configuration.")
    retention: int = Field(ge=1, le=30, description="Number of days to retain local audit messages.")
    reservation: int = Field(
        ge=0,
        le=100,
        description=(
            "Size in GiB of refreservation to set on ZFS dataset where the audit databases are stored. The "
            "refreservation specifies the minimum amount of space guaranteed to the dataset, and counts against the "
            "space available for other datasets in the zpool where the audit dataset is located."
        ),
    )
    quota: int = Field(
        ge=0,
        le=100,
        description=(
            "Size in GiB of the maximum amount of space that may be consumed by the dataset where the audit dabases are"
            " stored."
        ),
    )
    quota_fill_warning: int = Field(
        ge=5,
        le=80,
        description="Percentage used of dataset quota at which to generate a warning alert.",
    )
    quota_fill_critical: int = Field(
        ge=50,
        le=95,
        description="Percentage used of dataset quota at which to generate a critical alert.",
    )
    remote_logging_enabled: bool = Field(
        description=(
            "Logging to a remote syslog server is enabled on TrueNAS, and audit logs are included in what is sent "
            "remotely."
        ),
    )
    space: AuditEntrySpace = Field(
        description=(
            "ZFS dataset properties relating space used and available for the dataset where the audit databases are "
            "written."
        ),
    )
    enabled_services: AuditEntryEnabledServices = Field(
        description=(
            "JSON object with key denoting service, and value containing a JSON array of what aspects of this service "
            "are being audited. In the case of the SMB audit, the list contains share names of shares for which "
            "auditing is enabled."
        ),
    )


@model
class AuditQuery:
    services: list[AuditService] = Field(
        default=["MIDDLEWARE"],
        description="Array of services to include in the audit query.",
    )
    query_filters: QueryFilters = Field(
        api_name="query-filters",
        default=[],
        description="Array of filters to apply to the audit query results.",
    )
    query_options: QueryOptions = Field(
        api_name="query-options",
        default=QueryOptions(),
        description=(
            "If the query-option `force_sql_filters` is true, then the query will be converted into a more efficient "
            "form for better performance. This will not be possible if filters use keys within `svc_data` and "
            "`event_data`."
        ),
    )
    remote_controller: bool = Field(
        default=False,
        description=(
            "HA systems may direct the query to the 'remote' controller by including 'remote_controller=True'. The "
            "default is the 'current' controller."
        ),
    )


@model(omit=("extra", "count", "get"))
class AuditExportQueryOptions(QueryOptions):
    pass


@model
class AuditExport(AuditQuery):
    query_options: AuditExportQueryOptions = Field(api_name="query-options", default=AuditExportQueryOptions())
    export_format: Literal["CSV", "JSON", "YAML"] = Field(
        default="JSON",
        description="Format for exporting audit data.",
    )


@model(unknown="keep")
class AuditQueryResultItem:
    audit_id: UUID | None = Field(description="GUID uniquely identifying this specific audit event.")
    message_timestamp: int = Field(
        description="Unix timestamp for when the audit event was written to the auditing database.",
    )
    timestamp: datetime = Field(
        description="Converted ISO-8601 timestamp from application recording when event occurred.",
    )
    address: str = Field(description="IP address of client performing action that generated the audit message.")
    username: Multiline[str] = Field(description="Username used by client performing action.")
    session: UUID | None = Field(description="GUID uniquely identifying the client session.")
    service: AuditService = Field(
        description=(
            "Name of the service that generated the message. This will be one of the names specified in `services`."
        ),
    )
    service_data: dict | None = Field(
        description=(
            "JSON object containing variable data depending on the particular service. See TrueNAS auditing "
            "documentation for the service in question."
        ),
    )
    event: str = Field(
        description=(
            "Name of the event type that generated the audit record. Each service has its own unique event identifiers."
        ),
    )
    event_data: dict | None = Field(
        description=(
            "JSON object containing variable data depending on the particular event type. See TrueNAS auditing "
            "documentation for the service in question."
        ),
    )
    success: bool = Field(description="The action generating the event message succeeded.")


@model(update=True, omit=("id", "remote_logging_enabled", "space", "enabled_services"))
class AuditUpdate(AuditEntry):
    pass


@single_argument_args("data")
@model
class AuditDownloadReportArgs:
    report_name: str = Field(description="Name of the audit report to download.")


@model
class AuditDownloadReportResult:
    result: None = Field(description="Returns `null` when the audit report download is initiated.")


@model
class AuditExportArgs:
    data: AuditExport = Field(
        default=AuditExport(),
        description="Audit export configuration specifying services, filters, and format.",
    )


@model
class AuditExportResult:
    result: str = Field(description="Path to the exported audit data file.")


@model
class AuditQueryArgs:
    data: AuditQuery = Field(
        default=AuditQuery(),
        description="Audit query configuration specifying services, filters, and options.",
    )


AuditQueryResult = query_result(AuditQueryResultItem, name="AuditQueryResult")


@model
class AuditUpdateArgs:
    data: AuditUpdate = Field(description="Updated audit configuration settings.")


@model
class AuditUpdateResult:
    result: AuditEntry = Field(description="The updated audit configuration.")
