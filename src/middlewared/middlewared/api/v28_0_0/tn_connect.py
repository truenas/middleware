from datetime import datetime
from typing import Any, Literal

from pydantic import Field

from middlewared.api.base import (
    BaseModel,
    ForUpdateMetaclass,
    HttpsOnlyURL,
    LongNonEmptyString,
    Multiline,
    NonEmptyString,
)

__all__ = [
    "TrueNASConnectEntry",
    "TrueNASConnectGetRegistrationUriArgs",
    "TrueNASConnectGetRegistrationUriResult",
    "TrueNASConnectUpdate",
    "TrueNASConnectUpdateArgs",
    "TrueNASConnectUpdateResult",
    "TrueNASConnectGenerateClaimTokenArgs",
    "TrueNASConnectGenerateClaimTokenResult",
    "TrueNASConnectConfigChangedEvent",
    "TrueNASConnectIpsWithHostnamesArgs",
    "TrueNASConnectIpsWithHostnamesResult",
    "TrueNASConnectSign",
    "TrueNASConnectSignArgs",
    "TrueNASConnectSignature",
    "TrueNASConnectSignResponse",
    "TrueNASConnectSignResult",
    "TrueNASConnectEnrolledKey",
    "TrueNASConnectEnrolledKeysArgs",
    "TrueNASConnectEnrolledKeysResult",
    "TrueNASConnectEnrolledKeysChangedEvent",
    "TrueNASConnectEnrollKey",
    "TrueNASConnectEnrollKeyArgs",
    "TrueNASConnectEnrollKeyResponse",
    "TrueNASConnectEnrollKeyResult",
    "TrueNASConnectRevokeKeyArgs",
    "TrueNASConnectRevokeKeyResult",
]


class TrueNASConnectEntry(BaseModel):
    id: int = Field(description="Unique identifier for the TrueNAS Connect configuration.")
    enabled: bool = Field(description="Whether TrueNAS Connect service is enabled.")
    registration_details: dict[str, Any] = Field(
        description="Object containing registration information and credentials for TrueNAS Connect.",
    )
    status: NonEmptyString = Field(description="Current operational status of the TrueNAS Connect service.")
    status_reason: Multiline[NonEmptyString] = Field(
        description="Detailed explanation of the current status, including any error conditions.",
    )
    certificate: int | None = Field(
        description="ID of the SSL certificate used for TrueNAS Connect communications. `null` if using default.",
    )
    account_service_base_url: HttpsOnlyURL = Field(description="Base URL for the TrueNAS Connect account service API.")
    leca_service_base_url: HttpsOnlyURL = Field(
        description="Base URL for the Let's Encrypt Certificate Authority service used by TrueNAS Connect.",
    )
    tnc_base_url: HttpsOnlyURL = Field(description="Base URL for the TrueNAS Connect service.")
    heartbeat_url: HttpsOnlyURL = Field(
        description="URL endpoint for sending heartbeat signals to maintain connection status.",
    )
    api_base_url: HttpsOnlyURL = Field(
        description=(
            "Base URL for the TrueNAS Connect API. The TrueNAS Connect daemon on this system connects to its "
            "signaling endpoint and its STUN and TURN servers."
        ),
    )
    allowed_origins: list[str] = Field(
        description=(
            "Origins, besides the TrueNAS Connect web app, that may read `/api/versions` across origins, such as an "
            "ephemeral TrueNAS Connect environment or a local copy of a TrueNAS Connect client. Set with the private "
            "`tn_connect.update_environment`."
        ),
    )
    tier: Literal["FOUNDATION", "PLUS", "BUSINESS"] | None = Field(description="TrueNAS Connect tier.")
    last_heartbeat_failure_datetime: str | None = Field(
        description=(
            "Datetime of when the current heartbeat failure streak began. Null if heartbeat is not currently failing."
        ),
    )
    remote_access_enabled: bool = Field(
        description=(
            "Whether clients with an enrolled key may open remote access sessions through TrueNAS Connect. Turning it "
            "off closes the open sessions. It is turned off when TrueNAS Connect is disabled."
        ),
    )
    system_public_key: str | None = Field(
        description=(
            "Public key with which remote access clients verify that they are connected to this system. It is an "
            "uncompressed P-384 point in base64, or `null` until TrueNAS Connect is configured or the first client key "
            "is enrolled."
        ),
    )


class TrueNASConnectUpdate(BaseModel, metaclass=ForUpdateMetaclass):
    enabled: bool = Field(
        description=(
            "Whether to enable the TrueNAS Connect service. Disabling it also revokes all remote access client keys "
            "and removes the key with which clients verify this system, so clients have to enroll again."
        ),
    )
    remote_access_enabled: bool = Field(
        description="Whether to allow remote access sessions. TrueNAS Connect must be enabled.",
    )


class TrueNASConnectUpdateArgs(BaseModel):
    tn_connect_update: TrueNASConnectUpdate = Field(description="Updated TrueNAS Connect configuration.")


class TrueNASConnectUpdateResult(BaseModel):
    result: TrueNASConnectEntry = Field(description="The updated TrueNAS Connect configuration.")


class TrueNASConnectGetRegistrationUriArgs(BaseModel):
    pass


class TrueNASConnectGetRegistrationUriResult(BaseModel):
    result: LongNonEmptyString = Field(
        description="Registration URI for connecting this TrueNAS system to TrueNAS Connect.",
    )


class TrueNASConnectGenerateClaimTokenArgs(BaseModel):
    pass


class TrueNASConnectGenerateClaimTokenResult(BaseModel):
    result: NonEmptyString = Field(
        description="Generated claim token for authenticating with TrueNAS Connect services.",
    )


class TrueNASConnectConfigChangedEvent(BaseModel):
    fields: TrueNASConnectEntry = Field(description="Event data.")


class TrueNASConnectIpsWithHostnamesArgs(BaseModel):
    pass


class TrueNASConnectIpsWithHostnamesResult(BaseModel):
    result: dict[str, str]


class TrueNASConnectSign(BaseModel):
    payload: LongNonEmptyString = Field(
        description="A `hello` or `link.answer` payload of the truenas-connectd protocol, in base64.",
    )


class TrueNASConnectSignArgs(BaseModel):
    tn_connect_sign: TrueNASConnectSign = Field(description="What to sign.")


class TrueNASConnectSignature(BaseModel):
    alg: Literal["ecdsa-p384-sha384"] = Field(description="Signature algorithm.")
    sig: NonEmptyString = Field(description="The signature's `r` and `s`, 48 bytes each, in base64.")


class TrueNASConnectSignResponse(BaseModel):
    sigs: list[TrueNASConnectSignature] = Field(description="One signature for each algorithm of the system key.")


class TrueNASConnectSignResult(BaseModel):
    result: TrueNASConnectSignResponse = Field(description="Signatures over the payload.")


class TrueNASConnectEnrolledKey(BaseModel):
    key_id: NonEmptyString = Field(description="Identifier of the key, derived from the public key.")
    public_key: NonEmptyString = Field(description="The client's public key: an uncompressed P-384 point in base64.")
    name: NonEmptyString = Field(description="Name of the client.")
    account: NonEmptyString = Field(description="The only account that sessions opened with this key may log in to.")
    created_at: datetime = Field(description="When the key was enrolled.")
    revoked: bool = Field(
        description=(
            "Whether the key can't be used because its account is locked. It can be used again once the account is "
            "unlocked. Keys that were revoked with `tn_connect.revoke_key` are not in the list."
        ),
    )


class TrueNASConnectEnrolledKeysArgs(BaseModel):
    pass


class TrueNASConnectEnrolledKeysResult(BaseModel):
    result: list[TrueNASConnectEnrolledKey] = Field(description="Enrolled client keys.")


class TrueNASConnectEnrolledKeysChanged(BaseModel):
    keys: list[TrueNASConnectEnrolledKey] = Field(description="All enrolled client keys, after the change.")


class TrueNASConnectEnrolledKeysChangedEvent(BaseModel):
    fields: TrueNASConnectEnrolledKeysChanged = Field(description="Event data.")


class TrueNASConnectEnrollKey(BaseModel):
    name: NonEmptyString = Field(max_length=200, description="Name of the client, to recognize it in the list.")
    public_key: NonEmptyString = Field(description="The client's public key: an uncompressed P-384 point in base64.")
    account: NonEmptyString | None = Field(
        default=None,
        description=(
            "The only account that sessions opened with this key may log in to. `null` for the account that is logged "
            "in. Only an administrator may choose another account."
        ),
    )


class TrueNASConnectEnrollKeyArgs(BaseModel):
    tn_connect_enroll_key: TrueNASConnectEnrollKey = Field(description="The client key to enroll.")


class TrueNASConnectEnrollKeyResponse(BaseModel):
    key_id: NonEmptyString = Field(description="Identifier of the enrolled key.")
    system_public_key: NonEmptyString = Field(
        description=(
            "The system's public key, an uncompressed P-384 point in base64. The client must keep it to verify that "
            "its remote access sessions are with this system."
        ),
    )


class TrueNASConnectEnrollKeyResult(BaseModel):
    result: TrueNASConnectEnrollKeyResponse = Field(description="What the client needs to open sessions.")


class TrueNASConnectRevokeKeyArgs(BaseModel):
    key_id: NonEmptyString = Field(description="Identifier of the key to revoke.")


class TrueNASConnectRevokeKeyResult(BaseModel):
    result: None = Field(description="Returns `null` when the key is revoked.")
