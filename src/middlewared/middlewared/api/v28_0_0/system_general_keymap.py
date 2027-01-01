from middlewared.api.base import Field, model

__all__ = [
    "SystemGeneralKbdmapChoicesArgs",
    "SystemGeneralKbdmapChoicesResult",
]


@model
class SystemGeneralKbdmapChoicesArgs:
    pass


@model
class SystemGeneralKbdmapChoicesResult:
    result: dict[str, str] = Field(description="Object of available keyboard layout codes and their descriptive names.")
