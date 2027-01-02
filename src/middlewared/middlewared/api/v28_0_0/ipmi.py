from middlewared.api.base import Field, model

__all__ = [
    "IPMIIsLoadedArgs",
    "IPMIIsLoadedResult",
]


@model
class IPMIIsLoadedArgs:
    pass


@model
class IPMIIsLoadedResult:
    result: bool = Field(description="Returns `true` if IPMI modules are loaded and available, `false` otherwise.")
