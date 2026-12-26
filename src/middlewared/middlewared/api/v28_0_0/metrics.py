from typing import Annotated, Literal

from pydantic import Field

from middlewared.api.base import BaseModel, Excluded, ForUpdateMetaclass, NonEmptyString, excluded_field

__all__ = [
    "MetricsCollector",
    "MetricsEntity",
    "MetricsEntry",
    "MetricsField",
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
Timestamp = Annotated[int, Field(ge=0, le=253402300799)]


class MetricsEntry(BaseModel):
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


class MetricsUpdate(MetricsEntry, metaclass=ForUpdateMetaclass):
    id: Excluded = excluded_field()


class MetricsUpdateArgs(BaseModel):
    metrics_update: MetricsUpdate = Field(description="Updated metrics configuration.")


class MetricsUpdateResult(BaseModel):
    result: MetricsEntry = Field(description="The updated metrics configuration.")


class MetricsEntity(BaseModel):
    key: str = Field(
        description=(
            "Identifies the history of the entity. Save this value and not the name, because the name of a disk can "
            "change at each boot."
        ),
    )
    name: str | None = Field(description="Current name, such as `sda`. `null` for an entity that is not in the system.")


class MetricsField(BaseModel):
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


class MetricsCollector(BaseModel):
    name: str = Field(description="Name of the collector in `metrics.query`.")
    interval: int = Field(description="Seconds between two samples.")
    entities: list[MetricsEntity] = Field(
        description="All entities that have history, such as disks. Empty when nothing is recorded yet.",
    )
    fields: list[MetricsField] = Field(description="The values that each sample has.")


class MetricsListArgs(BaseModel):
    pass


class MetricsListResult(BaseModel):
    result: list[MetricsCollector] = Field(description="The collectors with their entities and fields.")


class MetricsQuery(BaseModel):
    collector: NonEmptyString = Field(description="Name of a collector, such as `disk`.")
    entities: list[NonEmptyString] | None = Field(
        default=None,
        description="Keys of the entities. `null` for all entities of the collector.",
    )
    fields: list[NonEmptyString] = Field(min_length=1, description="Names of the fields.")
    start: Timestamp = Field(description="Start of the time range in seconds since the epoch.")
    end: Timestamp = Field(description="End of the time range in seconds since the epoch.")
    points: int = Field(default=1000, ge=2, le=3000, description="The most points that the answer can have.")


class MetricsQueryArgs(BaseModel):
    query: MetricsQuery = Field(description="The values and the time range to read.")


class MetricsSeries(BaseModel):
    key: str = Field(description="Key of the entity.")
    name: str | None = Field(
        description="Current name. `null` for an unknown key and for an entity that is not in the system.",
    )
    fields: dict[str, list[int | None]] = Field(
        description="The values of each field, one for each time in `ts`. `null` for a time without a sample.",
    )
    resets: list[int] = Field(description="Times when the totals of this entity started again.")


class MetricsHistory(BaseModel):
    step: int = Field(description="Seconds between two points.")
    ts: list[int] = Field(
        description=(
            "Times of the points in seconds since the epoch. Each one is a multiple of `step`, so the first one can be "
            "before `start`."
        ),
    )
    entities: list[MetricsSeries] = Field(description="The values of each entity.")
    failovers: list[int] = Field(description="Times when the other controller became active.")


class MetricsQueryResult(BaseModel):
    result: MetricsHistory = Field(description="The history in the time range.")


class MetricsLiveEventSourceArgs(BaseModel):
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


class MetricsLiveEntity(BaseModel):
    key: str = Field(description="Key of the entity.")
    name: str | None = Field(
        description="Current name. `null` for an unknown key and for an entity that is not in the system.",
    )
    fields: dict[str, int | None] = Field(
        description="The value of each field. `null` when the kernel does not have it.",
    )
    reset: bool = Field(
        description=(
            "Whether the totals of this entity started again since the event before. There is then no rate between the "
            "two events."
        ),
    )


class MetricsLive(BaseModel):
    ts: float = Field(description="Time of the values in seconds since the epoch.")
    entities: list[MetricsLiveEntity] = Field(description="The values of each entity.")


class MetricsLiveEventSourceEvent(BaseModel):
    result: MetricsLive = Field(description="The current values.")
