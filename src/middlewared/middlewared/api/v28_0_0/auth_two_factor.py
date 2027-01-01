from middlewared.api.base import Field, model

__all__ = ["TwoFactorAuthEntry", "TwoFactorAuthUpdate", "TwoFactorAuthUpdateArgs", "TwoFactorAuthUpdateResult"]


@model
class TwoFactorAuthServices:
    ssh: bool = Field(default=False, description="Whether two-factor authentication is required for SSH connections.")


@model
class TwoFactorAuthEntry:
    enabled: bool = Field(description="Whether two-factor authentication is enabled system-wide.")
    services: TwoFactorAuthServices = Field(
        description="Configuration for which services require two-factor authentication.",
    )
    window: int = Field(ge=0, description="Time window in seconds for TOTP token validation (minimum 0).")
    id: int = Field(description="Unique identifier for the two-factor authentication configuration.")


@model(update=True, omit=("id",))
class TwoFactorAuthUpdate(TwoFactorAuthEntry):
    force: bool = Field(
        default=False,
        description="Allow updating security settings even if HA standby node is down. This option is not stored.",
    )


@model
class TwoFactorAuthUpdateArgs:
    auth_twofactor_update: TwoFactorAuthUpdate = Field(
        description="Updated two-factor authentication configuration settings.",
    )


@model
class TwoFactorAuthUpdateResult:
    result: TwoFactorAuthEntry = Field(description="The updated two-factor authentication configuration.")
