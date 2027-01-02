from middlewared.api.base import (
    Field,
    Multiline,
    Secret,
    model,
)

__all__ = [
    "AppRegistryEntry",
    "AppRegistryCreate",
    "AppRegistryUpdate",
    "AppRegistryCreateArgs",
    "AppRegistryCreateResult",
    "AppRegistryUpdateArgs",
    "AppRegistryUpdateResult",
    "AppRegistryDeleteArgs",
    "AppRegistryDeleteResult",
]


@model
class AppRegistryEntry:
    id: int = Field(description="Unique identifier for the container registry configuration.")
    name: str = Field(description="Human-readable name for the container registry.")
    description: Multiline[str] | None = Field(
        default=None,
        description="Optional description of the container registry or `null`.",
    )
    username: Secret[str] = Field(description="Username for registry authentication (masked for security).")
    password: Secret[str] = Field(
        description="Password or access token for registry authentication (masked for security).",
    )
    uri: str = Field(description="Container registry URI endpoint.")


@model(omit=("id",))
class AppRegistryCreate(AppRegistryEntry):
    uri: str = Field(
        default="https://index.docker.io/v1/",
        description="Container registry URI endpoint (defaults to Docker Hub).",
    )


@model
class AppRegistryCreateArgs:
    app_registry_create: AppRegistryCreate = Field(
        description="Container registry configuration data for the new registry.",
    )


@model
class AppRegistryCreateResult:
    result: AppRegistryEntry = Field(description="The created container registry configuration.")


@model(update=True)
class AppRegistryUpdate(AppRegistryCreate):
    pass


@model
class AppRegistryUpdateArgs:
    id: int = Field(description="ID of the container registry to update.")
    data: AppRegistryUpdate = Field(description="Updated container registry configuration data.")


@model
class AppRegistryUpdateResult:
    result: AppRegistryEntry = Field(description="The updated container registry configuration.")


@model
class AppRegistryDeleteArgs:
    id: int = Field(description="ID of the container registry to delete.")


@model
class AppRegistryDeleteResult:
    result: None = Field(description="Returns `null` when the container registry is successfully deleted.")
