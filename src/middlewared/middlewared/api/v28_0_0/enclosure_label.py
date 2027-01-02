from middlewared.api.base import Field, Multiline, model

__all__ = ["EnclosureLabelSetArgs", "EnclosureLabelSetResult"]


@model
class EnclosureLabelSetArgs:
    id: str = Field(description="Enclosure identifier to set the label for.")
    label: Multiline[str] = Field(description="New label to assign to the enclosure.")


@model
class EnclosureLabelSetResult:
    result: None = Field(description="Returns `null` when the enclosure label is successfully updated.")
