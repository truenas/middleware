from middlewared.api.base import Field, model

__all__ = ["SystemGeneralTimezoneChoicesArgs", "SystemGeneralTimezoneChoicesResult", "SystemGeneralTimezoneChoices"]


@model
class SystemGeneralTimezoneChoicesArgs:
    pass


SystemGeneralTimezoneChoices = dict[str, str]


@model
class SystemGeneralTimezoneChoicesResult:
    result: SystemGeneralTimezoneChoices = Field(
        description="Object of available timezone identifiers and their descriptive names.",
    )
