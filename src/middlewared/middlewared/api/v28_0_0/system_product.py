from typing import Literal

from middlewared.api.base import Field, Multiline, NonEmptyString, model

__all__ = (
    "SystemFeatureEnabledArgs",
    "SystemFeatureEnabledResult",
    "SystemLicenseUpdateArgs",
    "SystemLicenseUpdateResult",
    "SystemReleaseNotesUrlArgs",
    "SystemReleaseNotesUrlResult",
    "SystemProductTypeArgs",
    "SystemProductTypeResult",
    "SystemVersionArgs",
    "SystemVersionResult",
    "SystemVersionShortArgs",
    "SystemVersionShortResult",
)


@model
class SystemFeatureEnabledArgs:
    feature: NonEmptyString = Field(
        description=(
            "Feature to check for availability on this system. A feature this system does not "
            "recognize or does not gate is reported as available."
        ),
    )


@model
class SystemFeatureEnabledResult:
    result: bool = Field(description="Whether the specified feature is enabled on this system.")


@model
class SystemLicenseUpdateArgs:
    license: Multiline[NonEmptyString] = Field(description="License key to apply to the system.")


@model
class SystemLicenseUpdateResult:
    result: None = Field(description="Returns `null` on successful license update.")


@model
class SystemReleaseNotesUrlArgs:
    version_str: NonEmptyString | None = Field(
        default=None,
        description="Version string to get release notes for. `null` for current version.",
    )


@model
class SystemReleaseNotesUrlResult:
    result: str = Field(description="URL to the release notes for the specified version.")


@model
class SystemProductTypeArgs:
    pass


@model
class SystemProductTypeResult:
    result: Literal["COMMUNITY_EDITION", "ENTERPRISE"] = Field(description="Product type of this TrueNAS system.")


@model
class SystemVersionArgs:
    pass


@model
class SystemVersionResult:
    result: str = Field(description="Full version string of the TrueNAS system.")


@model
class SystemVersionShortArgs:
    pass


@model
class SystemVersionShortResult:
    result: str = Field(description="Short version string of the TrueNAS system.")
