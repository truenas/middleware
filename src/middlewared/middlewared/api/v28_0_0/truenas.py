from datetime import date
from typing import Literal

from middlewared.api.base import (
    Field,
    LongNonEmptyString,
    LongString,
    Multiline,
    NonEmptyString,
    Secret,
    model,
)

from .support import SupportNewTicket

__all__ = [
    "TrueNASSetProductionArgs",
    "TrueNASSetProductionResult",
    "TrueNASIsProductionArgs",
    "TrueNASIsProductionResult",
    "TrueNASAcceptEulaArgs",
    "TrueNASAcceptEulaResult",
    "TrueNASIsEulaAcceptedArgs",
    "TrueNASIsEulaAcceptedResult",
    "TrueNASGetEulaArgs",
    "TrueNASGetEulaResult",
    "TrueNASIsIxHardwareArgs",
    "TrueNASIsIxHardwareResult",
    "TrueNASGetChassisHardwareArgs",
    "TrueNASGetChassisHardwareResult",
    "TrueNASManagedByTruecommandArgs",
    "TrueNASManagedByTruecommandResult",
    "TrueNASLicenseUploadOptions",
    "TrueNASLicenseUploadArgs",
    "TrueNASLicenseUploadResult",
    "LicenseFeatureEntry",
    "LicenseInfoEntry",
    "TrueNASLicenseInfoArgs",
    "TrueNASLicenseInfoResult",
    "TrueNASLicenseFingerprintArgs",
    "TrueNASLicenseFingerprintResult",
    "EntitlementReason",
    "EntitlementEntry",
    "EntitlementsInfo",
    "TrueNASEntitlementsInfoArgs",
    "TrueNASEntitlementsInfoResult",
    "TrueNASEntitlementsCheckArgs",
    "TrueNASEntitlementsCheckResult",
    "HardwareType",
    "EntitlementFactsEntry",
    "TrueNASEntitlementsFactsArgs",
    "TrueNASEntitlementsFactsResult",
]


@model
class TrueNASManagedByTruecommandArgs:
    pass


@model
class TrueNASManagedByTruecommandResult:
    result: bool = Field(description="Whether this TrueNAS system is currently managed by TrueCommand.")


@model
class TrueNASGetChassisHardwareArgs:
    pass


@model
class TrueNASGetChassisHardwareResult:
    result: str = Field(description="Hardware chassis model identifier for this TrueNAS system.")


@model
class TrueNASIsIxHardwareArgs:
    pass


@model
class TrueNASIsIxHardwareResult:
    result: bool = Field(description="Whether this system is running on iXsystems hardware.")


@model
class TrueNASGetEulaArgs:
    pass


@model
class TrueNASGetEulaResult:
    result: Multiline[LongString] | None = Field(
        description="Full text of the End User License Agreement. `null` if no EULA is required.",
    )


@model
class TrueNASIsEulaAcceptedArgs:
    pass


@model
class TrueNASIsEulaAcceptedResult:
    result: bool = Field(description="Whether the End User License Agreement has been formally accepted.")


@model
class TrueNASAcceptEulaArgs:
    pass


@model
class TrueNASAcceptEulaResult:
    result: None = Field(description="Returns `null` on successful EULA acceptance.")


@model
class TrueNASIsProductionArgs:
    pass


@model
class TrueNASIsProductionResult:
    result: bool = Field(description="Whether this TrueNAS system is configured for production use.")


@model
class TrueNASSetProductionArgs:
    production: bool = Field(description="Whether to configure the system for production use.")
    attach_debug: bool = Field(
        default=False,
        description="Whether to attach debug information when transitioning to production mode.",
    )


@model
class TrueNASSetProductionResult:
    result: SupportNewTicket | None = Field(
        description="Support ticket details if system was newly marked as production. `null` otherwise.",
    )


@model
class TrueNASLicenseUploadOptions:
    ha_propagate: bool = Field(default=True, description="Propagate to another HA system.")


@model
class TrueNASLicenseUploadArgs:
    license: Secret[Multiline[LongNonEmptyString]] = Field(description="PEM-wrapped license to apply to the system.")
    options: TrueNASLicenseUploadOptions = Field(default=TrueNASLicenseUploadOptions(), description="Options.")


@model
class TrueNASLicenseUploadResult:
    result: None = Field(description="Returns `null` on successful license upload.")


@model
class LicenseFeatureEntry:
    """A single feature an installed license grants."""

    name: str = Field(description="Feature identifier, for example `SUPPORT` or `VMS`.")
    start_date: date | None = Field(
        description="Date the feature became active, or `null` when the license records no start date.",
    )
    expires_at: date | None = Field(description="Date the feature expires, or `null` when it is perpetual.")
    type: str | None = Field(
        description="Tier qualifier the feature carries, for example `GOLD`. `null` when it carries none.",
    )


@model
class LicenseInfoEntry:
    """An installed license, normalized identically whichever format produced it."""

    id: str = Field(description="Identifier of the installed license.")
    type: str = Field(
        description=(
            "License type: one of `ENTERPRISE`, `COMMERCIAL`, `COMMUNITY` or `UNKNOWN`. New values may be "
            "added; treat an unrecognized value as `UNKNOWN`."
        ),
    )
    model: str | None = Field(description="Hardware model the license was issued for, or `null` if unspecified.")
    features: list[LicenseFeatureEntry] = Field(description="Every feature this license grants.")
    serials: list[str] = Field(description="System serial numbers the license covers.")
    enclosures: dict[str, int] = Field(description="Count of licensed expansion shelves, keyed by enclosure model.")
    contract_type: str | None = Field(
        description="Support contract tier, or `null` when the license carries no support entitlement.",
    )
    issued_at: str | None = Field(
        description=(
            "When the license was issued, exactly as recorded in the license: an RFC 3339 UTC timestamp, or for a "
            "legacy-format license the `YYYY-MM-DD` start date of its support contract. `null` when not recorded."
        ),
    )


@model
class TrueNASLicenseInfoArgs:
    pass


@model
class TrueNASLicenseInfoResult:
    result: LicenseInfoEntry | None = Field(
        description="Parsed license, or `null` if no license is installed.",
    )


@model
class TrueNASLicenseFingerprintArgs:
    pass


@model
class TrueNASLicenseFingerprintResult:
    result: LongString = Field(description="Base64-encoded JSON of the system hardware fingerprint.")


EntitlementReason = Literal[
    "ENTITLED",
    "NO_LICENSE",
    "KEY_MISSING",
    "WRONG_HARDWARE",
    "TIER_INSUFFICIENT",
    "WRONG_LICENSE_TYPE",
    "NOT_GATED",
]


@model
class EntitlementEntry:
    """Decision for a single license-gated feature."""

    entitled: bool = Field(description="Whether this system is entitled to use the feature.")
    reason: EntitlementReason = Field(
        description=(
            "Machine-readable classification of the decision:\n"
            "\n"
            "* `ENTITLED`: the feature is available\n"
            "* `NO_LICENSE`: no license is installed and the feature requires one\n"
            "* `KEY_MISSING`: a license is installed but does not carry this feature\n"
            "* `WRONG_HARDWARE`: this hardware can never provide the feature\n"
            "* `TIER_INSUFFICIENT`: the support tier does not cover the feature\n"
            "* `WRONG_LICENSE_TYPE`: the license type does not cover the feature\n"
            "* `NOT_GATED`: nothing on this system restricts the feature\n"
            "\n"
            "New values may be added; treat an unrecognized value as a generic denial."
        )
    )
    message: Multiline[str] = Field(description="Human-readable explanation of the decision. Empty when entitled.")


@model
class EntitlementsInfo:
    features: dict[NonEmptyString, EntitlementEntry] = Field(
        description=(
            "Entitlement decision for every license-gated feature known to this system, keyed by feature "
            "identifier. Identifiers are added over time: ignore keys you do not recognize, and treat an "
            "absent key as not gated."
        )
    )


@model
class TrueNASEntitlementsInfoArgs:
    pass


@model
class TrueNASEntitlementsInfoResult:
    result: EntitlementsInfo = Field(description="Entitlement decisions for all license-gated features on this system.")


@model
class TrueNASEntitlementsCheckArgs:
    feature: NonEmptyString = Field(
        description=(
            "Feature identifier to evaluate. A feature this system does not gate is reported as "
            "`NOT_GATED`, the same as its absence from the `truenas.entitlements.info` map."
        )
    )


@model
class TrueNASEntitlementsCheckResult:
    result: EntitlementEntry = Field(description="Entitlement decision for the requested feature.")


HardwareType = Literal["TRUENAS", "COMMUNITY"]


@model
class EntitlementFactsEntry:
    hardware_type: HardwareType = Field(
        description="Hardware this system runs on. `TRUENAS` for TrueNAS appliance hardware, `COMMUNITY` otherwise.",
    )
    license_type: str | None = Field(
        description=(
            "Type of the installed license, e.g. `COMMUNITY`, `ENTERPRISE` or `COMMERCIAL`. "
            "`null` when no license issued by TrueNAS is installed."
        ),
    )


@model
class TrueNASEntitlementsFactsArgs:
    pass


@model
class TrueNASEntitlementsFactsResult:
    result: EntitlementFactsEntry = Field(description="Hardware and license facts for this system.")
