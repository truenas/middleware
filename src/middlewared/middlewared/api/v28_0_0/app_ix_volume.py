from middlewared.api.base import Field, NonEmptyString, model

__all__ = ["AppsIxVolumeEntry", "AppsIxVolumeExistsArgs", "AppsIxVolumeExistsResult"]


@model
class AppsIxVolumeEntry:
    app_name: NonEmptyString = Field(description="Name of the application that owns this iX volume.")
    name: NonEmptyString = Field(description="Name of the iX volume used for persistent storage.")


@model
class AppsIxVolumeExistsArgs:
    name: NonEmptyString = Field(description="Name of the iX volume to check for existence.")


@model
class AppsIxVolumeExistsResult:
    result: bool = Field(description="Returns `true` if the iX volume exists, `false` otherwise.")
