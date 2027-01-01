from typing import Literal, TypeAlias

from middlewared.api.base import (
    Field,
    NonEmptyString,
    model,
)

__all__ = [
    "ReportingExportsEntry",
    "ReportingExportsCreate",
    "ReportingExportsCreateArgs",
    "ReportingExportsCreateResult",
    "GraphiteExporter",
    "ReportingExporterUpdate",
    "ReportingExportsUpdateArgs",
    "ReportingExportsUpdateResult",
    "ReportingExportsDeleteArgs",
    "ReportingExportsDeleteResult",
    "ReportingExportsExporterSchemasArgs",
    "ReportingExportsExporterSchemasResult",
    "ReportingExporterSchema",
]


# Exporter models


@model
class GraphiteExporter:
    exporter_type: Literal["GRAPHITE"] = Field(description="Type of exporter - Graphite.")
    destination_ip: NonEmptyString = Field(description="IP address of the Graphite server.")
    destination_port: int = Field(ge=1, le=65535, description="Port number of the Graphite server.")
    prefix: str = Field(default="scale", description="Prefix to prepend to all metric names.")
    namespace: NonEmptyString = Field(description="Namespace to organize metrics under.")
    update_every: int = Field(
        default=1,
        ge=1,
        description="A change is ignored. `metrics.exporters` has the interval between metric updates.",
    )
    buffer_on_failures: int = Field(
        default=10,
        ge=1,
        description="A change is ignored. The last 10 updates wait when the Graphite server is unavailable.",
    )
    send_names_instead_of_ids: bool = Field(default=True, description="A change is ignored.")
    matching_charts: NonEmptyString = Field(
        default="*",
        description="A change is ignored. `metrics.exporters` has a list of the collectors to send.",
    )


ExporterType: TypeAlias = GraphiteExporter


# Reporting Exporter Service


@model
class ReportingExportsEntry:
    id: int = Field(description="Unique identifier for the reporting exporter.")
    enabled: bool = Field(description="Whether this exporter is enabled and active.")
    attributes: ExporterType = Field(description="Specific attributes for the exporter.")
    name: str = Field(description="User defined name of exporter configuration.")


@model(omit=("id",))
class ReportingExportsCreate(ReportingExportsEntry):
    pass


@model
class ReportingExportsCreateArgs:
    reporting_exporter_create: ReportingExportsCreate = Field(
        description="Configuration for the new reporting exporter.",
    )


@model
class ReportingExportsCreateResult:
    result: ReportingExportsEntry = Field(description="The newly created reporting exporter configuration.")


@model(update=True, omit=("id",))
class ReportingExporterUpdate(ReportingExportsEntry):
    pass


@model
class ReportingExportsUpdateArgs:
    id: int = Field(description="ID of the reporting exporter to update.")
    reporting_exporter_update: ReportingExporterUpdate = Field(
        description="Updated configuration for the reporting exporter.",
    )


@model
class ReportingExportsUpdateResult:
    result: ReportingExportsEntry = Field(description="The updated reporting exporter configuration.")


@model
class ReportingExportsDeleteArgs:
    id: int = Field(description="ID of the reporting exporter to delete.")


@model
class ReportingExportsDeleteResult:
    result: bool = Field(description="Whether the reporting exporter was successfully deleted.")


@model
class ReportingExportsExporterSchemasArgs:
    pass


@model(unknown="keep")
class ReportingExporterAttributeSchema:
    name: str = Field(api_name="_name_", description="Internal name of the exporter attribute.")
    title: str = Field(description="Human-readable title for the attribute.")
    required: bool = Field(
        api_name="_required_",
        description="Whether this attribute is required for the exporter configuration.",
    )


@model
class ReportingExporterSchema:
    key: str = Field(description="Unique key identifying the exporter type.")
    schema_: list[ReportingExporterAttributeSchema] = Field(
        api_name="schema",
        description="Array of attribute definitions for this exporter type.",
    )


@model
class ReportingExportsExporterSchemasResult:
    result: list[ReportingExporterSchema] = Field(description="Array of available exporter schema definitions.")
