from typing import Annotated, Literal

from middlewared.api.base import (
    Field,
    Limits,
    NonEmptyString,
    model,
)

__all__ = [
    "MetricsCollector",
    "MetricsEntity",
    "MetricsEntry",
    "MetricsExportersCreate",
    "MetricsExportersCreateArgs",
    "MetricsExportersCreateResult",
    "MetricsExportersDeleteArgs",
    "MetricsExportersDeleteResult",
    "MetricsExportersEntry",
    "MetricsExportersUpdate",
    "MetricsExportersUpdateArgs",
    "MetricsExportersUpdateResult",
    "MetricsField",
    "MetricsGraphiteExporter",
    "MetricsHistory",
    "MetricsListArgs",
    "MetricsListResult",
    "MetricsLive",
    "MetricsLiveEntity",
    "MetricsLiveEventSourceArgs",
    "MetricsLiveEventSourceEvent",
    "MetricsQuery",
    "MetricsQueryArgs",
    "MetricsQueryResult",
    "MetricsSeries",
    "MetricsUpdate",
    "MetricsUpdateArgs",
    "MetricsUpdateResult",
]

# The last second of the year 9999
Timestamp = Annotated[int, Limits(ge=0, le=253402300799)]


@model
class MetricsEntry:
    id: int = Field(description="Placeholder identifier. Not used as there is only one.")
    keep_fine_days: int = Field(
        ge=1,
        le=30,
        description=(
            "Number of days to keep the samples with an interval of less than 5 minutes. They need the most space, "
            "about 1.2 MB a day for each disk, network interface and CPU thread."
        ),
    )
    keep_5m_days: int = Field(ge=7, le=365, description="Number of days to keep one sample for each 5 minutes.")
    keep_1h_days: int = Field(
        ge=365,
        le=3650,
        description=(
            "Number of days to keep one sample for each hour. They need about 0.8 MB a year for each disk, network "
            "interface and CPU thread."
        ),
    )


@model(update=True, omit=("id",))
class MetricsUpdate(MetricsEntry):
    pass


@model
class MetricsUpdateArgs:
    metrics_update: MetricsUpdate = Field(description="Updated metrics configuration.")


@model
class MetricsUpdateResult:
    result: MetricsEntry = Field(description="The updated metrics configuration.")


@model
class MetricsEntity:
    key: str = Field(
        description=(
            "Identifies the history of the entity. Save this value and not the name, because the name of a disk can "
            "change at each boot."
        ),
    )
    name: str | None = Field(description="Current name, such as `sda`. `null` for an entity that is not in the system.")


@model
class MetricsField:
    name: str = Field(description="Name of the field in `metrics.query`.")
    kind: Literal["total", "gauge", "peak"] = Field(
        description=(
            "How to read the values.\n"
            "\n"
            "* `total`: A count that only goes up until the kernel starts it again\n"
            "* `gauge`: The value at one moment\n"
            "* `peak`: The highest rate since the point before, which only samples of 5 minutes and 1 hour have"
        ),
    )
    unit: str = Field(description="Unit of the values. Empty for a field without a unit.")
    description: str = Field(description="What the field counts.")


@model
class MetricsCollector:
    name: str = Field(description="Name of the collector in `metrics.query`.")
    interval: int = Field(description="Seconds between two samples.")
    entities: list[MetricsEntity] = Field(
        description="All entities that have history, such as disks. Empty when nothing is recorded yet.",
    )
    fields: list[MetricsField] = Field(description="The values that each sample has.")


@model
class MetricsListArgs:
    pass


@model
class MetricsListResult:
    result: list[MetricsCollector] = Field(description="The collectors with their entities and fields.")


@model
class MetricsQuery:
    collector: NonEmptyString = Field(description="Name of a collector, such as `disk`.")
    entities: list[NonEmptyString] | None = Field(
        default=None,
        description="Keys of the entities. `null` for all entities of the collector.",
    )
    fields: list[NonEmptyString] = Field(min_length=1, description="Names of the fields.")
    start: Timestamp = Field(description="Start of the time range in seconds since the epoch.")
    end: Timestamp = Field(description="End of the time range in seconds since the epoch.")
    points: int = Field(default=1000, ge=2, le=3000, description="The most points that the answer can have.")


@model
class MetricsQueryArgs:
    query: MetricsQuery = Field(description="The values and the time range to read.")


@model
class MetricsSeries:
    key: str = Field(description="Key of the entity.")
    name: str | None = Field(
        description="Current name. `null` for an unknown key and for an entity that is not in the system.",
    )
    fields: dict[str, list[int | None]] = Field(
        description="The values of each field, one for each time in `ts`. `null` for a time without a sample.",
    )
    resets: list[int] = Field(description="Times when the totals of this entity started again.")


@model
class MetricsHistory:
    step: int = Field(description="Seconds between two points.")
    ts: list[int] = Field(
        description=(
            "Times of the points in seconds since the epoch. Each one is a multiple of `step`, so the first one can be "
            "before `start`."
        ),
    )
    entities: list[MetricsSeries] = Field(description="The values of each entity.")
    failovers: list[int] = Field(description="Times when the other controller became active.")


@model
class MetricsQueryResult:
    result: MetricsHistory = Field(description="The history in the time range.")


@model
class MetricsLiveEventSourceArgs:
    collector: NonEmptyString = Field(description="Name of a collector, such as `disk`.")
    entities: list[NonEmptyString] | None = Field(
        default=None,
        description="Keys of the entities. `null` for all entities that are in the system.",
    )
    fields: list[NonEmptyString] = Field(
        min_length=1,
        description="Names of the fields. The ones of the kind `peak` are only in the history.",
    )
    interval: int = Field(default=1, ge=1, le=300, description="Seconds between two events.")


@model
class MetricsLiveEntity:
    key: str = Field(description="Key of the entity.")
    name: str | None = Field(
        description="Current name. `null` for an unknown key and for an entity that is not in the system.",
    )
    fields: dict[str, int | None] = Field(
        description="The value of each field. `null` when the system does not have it.",
    )
    reset: bool = Field(
        description=(
            "Whether the totals of this entity started again since the event before. There is then no rate between the "
            "two events."
        ),
    )


@model
class MetricsLive:
    ts: float = Field(description="Time of the values in seconds since the epoch.")
    entities: list[MetricsLiveEntity] = Field(description="The values of each entity.")


@model
class MetricsLiveEventSourceEvent:
    result: MetricsLive = Field(description="The current values.")


@model
class MetricsGraphiteExporter:
    type: Literal["GRAPHITE"] = Field(description="Send the metrics to a Graphite server over TCP.")
    host: NonEmptyString = Field(description="IP address or hostname of the Graphite server.")
    port: int = Field(
        default=2003,
        ge=1,
        le=65535,
        description="Port of the Graphite server for the plaintext protocol.",
    )
    prefix: str = Field(default="truenas", description="Start of the path of each metric. It can be empty.")
    namespace: NonEmptyString = Field(
        description=(
            "Second part of the path of each metric, such as the hostname. The complete path is "
            "`<prefix>.<namespace>.<collector>.<entity>.<field>`."
        ),
    )


@model
class MetricsExportersEntry:
    id: int = Field(description="Unique identifier of the exporter.")
    name: NonEmptyString = Field(description="Unique name of the exporter.")
    enabled: bool = Field(default=True, description="Whether the exporter sends metrics.")
    interval: Literal[5, 10, 15, 20, 30, 60, 300] = Field(
        default=60,
        description=(
            "Seconds between two values of the same metric. Samples with a longer interval are sent each time they are "
            "new. For Graphite, use the interval at which the server stores the values."
        ),
    )
    collectors: list[NonEmptyString] = Field(
        default=[],
        description="Names of the collectors to send, from `metrics.list`. An empty list sends all of them.",
    )
    attributes: MetricsGraphiteExporter = Field(description="Settings that depend on the type of the exporter.")


@model(omit=("id",))
class MetricsExportersCreate(MetricsExportersEntry):
    pass


@model
class MetricsExportersCreateArgs:
    metrics_exporter_create: MetricsExportersCreate = Field(description="Configuration of the new exporter.")


@model
class MetricsExportersCreateResult:
    result: MetricsExportersEntry = Field(description="The new exporter.")


@model(update=True, omit=("id",))
class MetricsExportersUpdate(MetricsExportersEntry):
    pass


@model
class MetricsExportersUpdateArgs:
    id: int = Field(description="ID of the exporter to update.")
    metrics_exporter_update: MetricsExportersUpdate = Field(description="Updated configuration of the exporter.")


@model
class MetricsExportersUpdateResult:
    result: MetricsExportersEntry = Field(description="The updated exporter.")


@model
class MetricsExportersDeleteArgs:
    id: int = Field(description="ID of the exporter to delete.")


@model
class MetricsExportersDeleteResult:
    result: Literal[True] = Field(description="Always `true` when the exporter was deleted.")
