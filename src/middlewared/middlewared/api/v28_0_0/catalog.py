from datetime import datetime
from typing import Any

from middlewared.api.base import Field, LongString, Multiline, NonEmptyString, model

__all__ = [
    "CatalogEntry",
    "CatalogUpdate",
    "CatalogUpdateArgs",
    "CatalogUpdateResult",
    "CatalogTrainsArgs",
    "CatalogTrainsResult",
    "CatalogTrainsResponse",
    "CatalogSyncArgs",
    "CatalogSyncResult",
    "CatalogSyncedArgs",
    "CatalogSyncedResult",
    "CatalogAppInfo",
    "CatalogAppsArgs",
    "CatalogAppsResult",
    "CatalogAppsResponse",
    "CatalogAppDetails",
    "CatalogGetAppDetailsArgs",
    "CatalogGetAppDetailsResult",
    "CatalogApps",
    "CatalogAppVersionDetails",
]


@model
class CatalogEntry:
    id: NonEmptyString = Field(description="Unique identifier for the catalog.")
    label: Multiline[NonEmptyString] = Field(
        pattern=r"^\w+[\w.-]*$",
        description="Catalog identifier. Must start with alphanumeric, then allow alphanumeric, periods, and hyphens.",
    )
    preferred_trains: list[NonEmptyString] = Field(description="Array of preferred train names for this catalog.")
    location: NonEmptyString = Field(description="Git repository URL or local path to the catalog.")


@model(update=True)
class CatalogUpdate:
    preferred_trains: list[NonEmptyString] = Field(
        description="Updated array of preferred train names for the catalog.",
    )


@model
class CatalogUpdateArgs:
    data: CatalogUpdate = Field(description="Catalog update parameters.")


@model
class CatalogUpdateResult:
    result: CatalogEntry = Field(description="The updated catalog configuration.")


@model
class CatalogTrainsArgs:
    pass


type CatalogTrainsResponse = list[NonEmptyString]


@model
class CatalogTrainsResult:
    result: CatalogTrainsResponse = Field(description="Array of available train names in the catalog.")


@model
class CatalogSyncArgs:
    pass


@model
class CatalogSyncResult:
    result: None = Field(description="Returns `null` when the catalog sync is successfully completed.")


@model
class CatalogSyncedArgs:
    pass


@model
class CatalogSyncedResult:
    result: bool = Field(description="Returns `true` if the catalog has been synced at least once, `false` otherwise.")


@model
class Maintainer:
    name: str = Field(description="Name of the app maintainer.")
    email: str = Field(description="Email address of the app maintainer.")
    url: str | None = Field(description="Website URL of the app maintainer or `null`.")


@model(unknown="keep")
class CatalogAppInfo:
    app_readme: Multiline[LongString] | None = Field(description="HTML content of the app README.")
    categories: list[str] = Field(description="List of categories for the app.")
    description: Multiline[str] = Field(description="Short description of the app.")
    healthy: bool = Field(description="Health status of the app.")
    healthy_error: Multiline[str] | None = Field(default=None, description="Error if app is not healthy.")
    home: str = Field(description="Homepage URL of the app.")
    location: str = Field(description="Local path to the app's location.")
    latest_version: str | None = Field(description="Latest available app version.")
    latest_app_version: str | None = Field(description="Latest available app version in repository.")
    latest_human_version: str | None = Field(description="Human-readable version of the app.")
    last_update: datetime | None = Field(description="Timestamp of the last update in ISO format.")
    name: str = Field(description="Name of the app.")
    recommended: bool = Field(description="Indicates if the app is recommended.")
    title: str = Field(description="Title of the app.")
    maintainers: list[Maintainer] = Field(description="List of app maintainers.")
    tags: list[str] = Field(description="Tags associated with the app.")
    screenshots: list[str] = Field(description="List of screenshot URLs.")
    sources: list[str] = Field(description="List of source URLs.")
    icon_url: str | None = Field(default=None, description="URL of the app icon.")


@model
class CatalogAppDetails(CatalogAppInfo):
    versions: dict[str, Any] = Field(description="Mapping of version strings.")


@model
class CatalogApps:
    cache: bool = Field(default=True, description="Whether to use cached catalog data if available.")
    cache_only: bool = Field(default=False, description="Whether to only return cached data without fetching updates.")
    retrieve_all_trains: bool = Field(default=True, description="Whether to retrieve apps from all available trains.")
    trains: list[NonEmptyString] = Field(
        default_factory=list,
        description="Specific train names to retrieve apps from (empty array means all trains).",
    )


@model
class CatalogAppsArgs:
    data: CatalogApps = Field(description="Catalog apps query parameters.")


type CatalogTrainInfo = dict[str, CatalogAppInfo]


type CatalogAppsResponse = dict[str, CatalogTrainInfo]


@model
class CatalogAppsResult:
    result: CatalogAppsResponse = Field(description="Object mapping train names to their app information.")


@model
class CatalogAppVersionDetails:
    train: NonEmptyString = Field(description="Train name where the app version is located.")


@model
class CatalogGetAppDetailsArgs:
    app_name: NonEmptyString = Field(description="Name of the app to get details for.")
    app_version_details: CatalogAppVersionDetails = Field(
        description="Version and train information for the specific app.",
    )


@model
class CatalogGetAppDetailsResult:
    result: CatalogAppDetails = Field(
        description="Detailed information about the requested app, including all available versions.",
    )
