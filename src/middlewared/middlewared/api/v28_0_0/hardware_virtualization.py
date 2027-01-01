from middlewared.api.base import Field, model

__all__ = ("HardwareVirtualizationVariantArgs", "HardwareVirtualizationVariantResult")


@model
class HardwareVirtualizationVariantArgs:
    pass


@model
class HardwareVirtualizationVariantResult:
    result: str = Field(description="The hardware virtualization variant available on this system.")
