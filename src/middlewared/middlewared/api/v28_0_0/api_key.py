from datetime import datetime
from typing import Annotated, Any, Literal

from middlewared.api.base import (
    Before,
    Field,
    HttpVerb,
    LocalUsername,
    NonEmptyString,
    RemoteUsername,
    Secret,
    model,
)

__all__ = [
    "ApiKeyEntry",
    "ApiKeyEntryWithKey",
    "ApiKeyCreate",
    "ApiKeyUpdate",
    "ApiKeyCreateArgs",
    "ApiKeyCreateResult",
    "ApiKeyUpdateArgs",
    "ApiKeyUpdateResult",
    "ApiKeyDeleteArgs",
    "ApiKeyDeleteResult",
    "ApiKeyMyKeysArgs",
    "ApiKeyMyKeysResult",
    "ApiKeyConvertRawKeyArgs",
    "ApiKeyConvertRawKeyResult",
    "ApiKeyScramData",
]


def strip_whitespace(value: Any) -> Any:
    return value.strip() if isinstance(value, str) else value


@model
class AllowListItem:
    method: HttpVerb = Field(description="Method allowed for this API endpoint.")
    resource: NonEmptyString = Field(description="API resource path or endpoint this permission applies to.")


@model
class ApiKeyEntry:
    id: int = Field(description="Unique identifier for the API key.")
    name: Annotated[NonEmptyString, Before(strip_whitespace)] = Field(
        max_length=200,
        description="Human-readable name for the API key.",
    )
    username: LocalUsername | RemoteUsername | None = Field(
        description="Username associated with the API key or `null` for system keys.",
    )
    user_identifier: int | str = Field(description="User ID (numeric) or SID (string) that owns this API key.")
    iterations: int = Field(description="Number of iterations of PBKDF2-SHA512.")
    salt: Secret[str] = Field(description="Base64 encoded salt for API key.")
    stored_key: Secret[str] = Field(description="SCRAM StoredKey for API key.")
    server_key: Secret[str] = Field(description="SCRAM ServerKey for API key.")
    created_at: datetime = Field(description="Timestamp when the API key was created.")
    expires_at: datetime | None = Field(
        default=None,
        description="Expiration timestamp for the API key or `null` for no expiration.",
    )
    local: bool = Field(
        description="Whether the API key belongs to a local user account rather than a directory services one.",
    )
    revoked: bool = Field(description="Whether the API key has been revoked and is no longer valid.")
    revoked_reason: str | None = Field(description="Reason for API key revocation or `null` if not revoked.")


@model
class ApiKeyEntryWithKey(ApiKeyEntry):
    key: str = Field(description="The actual API key value (only returned on creation).")
    client_key: str = Field(description="Pre-computed SCRAM ClientKey.")


@model(
    omit=(
        "id",
        "user_identifier",
        "salt",
        "stored_key",
        "server_key",
        "iterations",
        "created_at",
        "local",
        "revoked",
        "revoked_reason",
    ),
)
class ApiKeyCreate(ApiKeyEntry):
    username: LocalUsername | RemoteUsername


@model
class ApiKeyCreateArgs:
    api_key_create: ApiKeyCreate = Field(description="API key configuration data for the new key.")


@model
class ApiKeyCreateResult:
    result: ApiKeyEntryWithKey = Field(description="The created API key with the actual key value.")


@model(update=True, omit=("username",))
class ApiKeyUpdate(ApiKeyCreate):
    reset: bool = Field(description="Whether to regenerate a new API key value for this entry.")


@model
class ApiKeyUpdateArgs:
    id: int = Field(description="ID of the API key to update.")
    api_key_update: ApiKeyUpdate = Field(description="Updated API key configuration data.")


@model
class ApiKeyUpdateResult:
    result: ApiKeyEntryWithKey | ApiKeyEntry = Field(
        description="The updated API key (includes key value if reset was performed).",
    )


@model
class ApiKeyDeleteArgs:
    id: int = Field(description="ID of the API key to delete.")


@model
class ApiKeyDeleteResult:
    result: Literal[True] = Field(description="Returns `true` when the API key is successfully deleted.")


@model
class ApiKeyMyKeysArgs:
    pass


@model
class ApiKeyMyKeysResult:
    result: list[ApiKeyEntry] = Field(description="Array of API keys owned by the current authenticated user.")


@model
class ApiKeyConvertRawKeyArgs:
    raw_key: Secret[NonEmptyString] = Field(description="The raw API key to convert (format: id-key).")


@model
class ApiKeyScramData:
    api_key_id: int = Field(description="API key ID.")
    iterations: int = Field(description="Number of iterations of PBKDF2-SHA512.")
    salt: str = Field(description="Base64 encoded salt for API key.")
    client_key: str = Field(description="Pre-computed SCRAM ClientKey.")
    stored_key: str = Field(description="SCRAM StoredKey for API key.")
    server_key: str = Field(description="SCRAM ServerKey for API key.")


@model
class ApiKeyConvertRawKeyResult:
    result: ApiKeyScramData = Field(description="SCRAM authentication data derived from the raw API key.")
