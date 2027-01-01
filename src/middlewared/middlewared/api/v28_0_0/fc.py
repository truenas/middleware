from middlewared.api.base import Field, model

__all__ = [
    "FCCapableArgs",
    "FCCapableResult",
]


@model
class FCCapableArgs:
    pass


@model
class FCCapableResult:
    result: bool = Field(description="Returns `true` if the system has Fibre Channel capabilities, `false` otherwise.")
