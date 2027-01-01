from middlewared.api.base import Field, model

__all__ = ("SystemGlobalIDIdArgs", "SystemGlobalIDIdResult")


@model
class SystemGlobalIDIdArgs:
    pass


@model
class SystemGlobalIDIdResult:
    result: str = Field(description="Unique system identifier.")
