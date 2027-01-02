from middlewared.api.base import (
    Field,
    LongString,
    Multiline,
    NonEmptyString,
    model,
)

from .cloud_sync_providers import CloudCredentialProvider

__all__ = [
    "CloudCredentialCreate",
    "CloudCredentialUpdate",
    "CredentialsEntry",
    "CredentialsCreateArgs",
    "CredentialsCreateResult",
    "CredentialsUpdateArgs",
    "CredentialsUpdateResult",
    "CredentialsDeleteArgs",
    "CredentialsDeleteResult",
    "CredentialsVerifyArgs",
    "CredentialsVerifyData",
    "CredentialsVerifyResult",
    "CredentialsS3ProviderChoicesArgs",
    "CredentialsS3ProviderChoicesResult",
]


@model
class CredentialsEntry:
    id: int = Field(description="Unique identifier for the cloud credential.")
    name: NonEmptyString = Field(description="Human-readable name for the cloud credential.")
    provider: CloudCredentialProvider = Field(
        description="Cloud provider configuration including type and authentication details.",
    )


@model(omit=("id",))
class CloudCredentialCreate(CredentialsEntry):
    pass


@model(update=True)
class CloudCredentialUpdate(CloudCredentialCreate):
    pass


@model
class CredentialsCreateArgs:
    cloud_sync_credentials_create: CloudCredentialCreate = Field(
        description="Cloud credential configuration data for the new credential.",
    )


@model
class CredentialsCreateResult:
    result: CredentialsEntry = Field(description="The created cloud credential configuration.")


@model
class CredentialsUpdateArgs:
    id: int = Field(description="ID of the cloud credential to update.")
    cloud_sync_credentials_update: CloudCredentialUpdate = Field(
        description="Updated cloud credential configuration data.",
    )


@model
class CredentialsUpdateResult:
    result: CredentialsEntry = Field(description="The updated cloud credential configuration.")


@model
class CredentialsDeleteArgs:
    id: int = Field(description="ID of the cloud credential to delete.")


@model
class CredentialsDeleteResult:
    result: bool = Field(description="Returns `true` when the cloud credential is successfully deleted.")


@model
class CredentialsVerifyArgs:
    cloud_sync_credentials_create: CloudCredentialProvider = Field(
        description="Cloud provider configuration to verify connectivity and authentication.",
    )


@model
class CredentialsVerifyData:
    valid: bool = Field(description="Whether the cloud credentials are valid and functional.")
    error: Multiline[LongString] | None = Field(
        default=None,
        description="Error message if credential verification failed or `null` on success.",
    )
    excerpt: Multiline[LongString] | None = Field(
        default=None,
        description="Logs excerpt (or `null` if no error occurred).",
    )


@model
class CredentialsVerifyResult:
    result: CredentialsVerifyData = Field(description="Outcome of the cloud credential verification.")


@model
class CredentialsS3ProviderChoicesArgs:
    pass


@model
class CredentialsS3ProviderChoicesResult:
    result: dict[str, str]
