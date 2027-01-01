from middlewared.api.base import Field, model

__all__ = [
    "SystemDatasetEntry",
    "SystemDatasetPoolChoicesArgs",
    "SystemDatasetPoolChoicesResult",
    "SystemDatasetUpdateArgs",
    "SystemDatasetUpdateResult",
]


@model
class SystemDatasetEntry:
    id: int = Field(description="Unique identifier for the system dataset configuration.")
    pool: str = Field(description="Name of the pool hosting the system dataset.")
    pool_set: bool = Field(description="Whether a pool has been explicitly set for the system dataset.")
    uuid: str = Field(description="UUID of the system dataset.")
    basename: str = Field(description="Base name of the system dataset.")
    path: str | None = Field(description="Filesystem path to the system dataset. `null` if not mounted.")


@model(update=True)
class SystemDatasetUpdate:
    pool: str | None = Field(
        description="The name of a valid pool configured in the system to host the system dataset.",
    )
    pool_exclude: str | None = Field(
        description="The name of a pool to not place the system dataset on if `pool` is not provided.",
    )


@model
class SystemDatasetPoolChoicesArgs:
    include_current_pool: bool = Field(default=True, description="Include the currently set pool in the result.")


@model
class SystemDatasetPoolChoicesResult:
    result: dict[str, str] = Field(description="Names of pools that can be used for configuring system dataset.")


@model
class SystemDatasetUpdateArgs:
    data: SystemDatasetUpdate = Field(description="Updated configuration for the system dataset.")


@model
class SystemDatasetUpdateResult:
    result: SystemDatasetEntry = Field(description="The updated system dataset configuration.")
