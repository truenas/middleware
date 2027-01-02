from typing import Annotated, Literal

from middlewared.api.base import (
    EmailStr,
    Field,
    FullAdmin,
    Limits,
    Multiline,
    Secret,
    model,
)

__all__ = ["SNMPEntry", "SNMPUpdate", "SNMPUpdateArgs", "SNMPUpdateResult"]

_CONTACT_PATTERN = r"^[-_a-zA-Z0-9\s]*$"
_COMMUNITY_PATTERN = r"^[!\$%&()\+\-_={}\[\]<>,\.\?a-zA-Z0-9\s]*$"
_V3SecretString = Annotated[str, Limits(pattern=r'^[^"]*$')]


@model
class SNMPEntry:
    id: int = Field(description="Placeholder identifier.  Not used as there is only one.")
    location: str = Field(description="A comment describing the physical location of the server.")
    contact: EmailStr | Annotated[str, Limits(pattern=_CONTACT_PATTERN)] = Field(
        description="Contact information for the system administrator (email or name).",
    )
    traps: bool = Field(description="Whether SNMP traps are enabled.")
    v3: bool = Field(
        description=(
            "Whether SNMP version 3 is enabled.  Enabling version 3 also requires username, authtype and password."
        ),
    )
    community: str = Field(
        pattern=_COMMUNITY_PATTERN,
        default="public",
        description=(
            "SNMP community string for v1/v2c access. Allows letters and numbers: a-zA-Z0-9 special characters: "
            "!$%&()+-_={}[]<>,.? and spaces. Notable excluded characters: # / \\ @."
        ),
    )
    v3_username: str = Field(max_length=20, description="Username for SNMP version 3 authentication.")
    v3_authtype: Literal["", "MD5", "SHA"] = Field(
        description="Authentication type for SNMP version 3 (empty string means no authentication).",
    )
    v3_password: Secret[str] = Field(description="Password for SNMP version 3 authentication.")
    v3_privproto: Literal[None, "AES", "DES"] | None = Field(
        description=(
            "Privacy protocol for SNMP version 3 encryption. `null` means no encryption. If set, ['AES'|'DES'], a "
            "`privpassphrase` must be supplied."
        ),
    )
    v3_privpassphrase: Secret[str | None] = Field(
        default=None,
        description="Privacy passphrase for SNMP version 3 encryption. This field is required when `privproto` is set.",
    )
    options: FullAdmin[Multiline[str]] = Field(
        description=(
            "Additional SNMP daemon configuration options. Manual settings should be used with caution as they may "
            "render the SNMP service non-functional."
        ),
    )
    zilstat: bool = Field(description="Whether to enable ZFS dataset statistics collection for SNMP.")


@model(update=True, omit=("id",))
class SNMPUpdate(SNMPEntry):
    """Changes to the SNMP service configuration.

    A double quote is rejected on the two secrets quoted into the `createUser` line of `snmpd.conf`.
    It would otherwise let the caller append directives, `rwcommunity` say, that `options` is marked to deny.
    """

    location: str
    contact: EmailStr | Annotated[str, Limits(pattern=_CONTACT_PATTERN)]
    community: str = Field(pattern=_COMMUNITY_PATTERN)
    v3_username: str = Field(max_length=20)
    v3_password: Secret[_V3SecretString]
    v3_privpassphrase: Secret[_V3SecretString | None] = Field(default=None)


@model
class SNMPUpdateArgs:
    snmp_update: SNMPUpdate = Field(description="Data to update the SNMP service configuration.")


@model
class SNMPUpdateResult:
    result: SNMPEntry = Field(description="The updated SNMP service configuration.")
