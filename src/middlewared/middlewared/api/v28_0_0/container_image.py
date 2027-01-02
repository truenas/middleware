from middlewared.api.base import Field, model

__all__ = [
    "ContainerImageQueryRegistryArgs",
    "ContainerImageQueryRegistryResult",
    "ContainerImageQueryRegistryResultImage",
    "ContainerImageQueryRegistryResultImageVersion",
]


@model
class ContainerImageQueryRegistryArgs:
    pass


@model
class ContainerImageQueryRegistryResult:
    result: list["ContainerImageQueryRegistryResultImage"]


@model
class ContainerImageQueryRegistryResultImage:
    name: str = Field(description="Image name.")
    versions: list["ContainerImageQueryRegistryResultImageVersion"] = Field(description="Available image versions.")


@model
class ContainerImageQueryRegistryResultImageVersion:
    version: str = Field(description="Image version name.")
