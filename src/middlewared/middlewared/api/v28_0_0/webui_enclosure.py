from middlewared.api.base import Field, model

__all__ = [
    "WebUIEnclosureDashboardArgs",
    "WebUIEnclosureDashboardResult",
]


@model
class WebUIEnclosureDashboardArgs:
    pass


@model
class WebUIEnclosureDashboardResult:
    result: list[dict] = Field(description="Array of enclosure information objects for the web UI dashboard display.")
