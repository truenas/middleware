from typing import Annotated, Literal

from middlewared.api.base import (
    Field,
    FullAdmin,
    Limits,
    LongString,
    Multiline,
    TcpPort,
    model,
)

__all__ = [
    "SSHEntry",
    "SSHUpdate",
    "SSHBindifaceChoicesArgs",
    "SSHBindifaceChoicesResult",
    "SSHUpdateArgs",
    "SSHUpdateResult",
]


@model
class SSHEntry:
    id: int = Field(description="Unique identifier for the SSH service configuration.")
    bindiface: list[str] = Field(description="Array of network interface names to bind the SSH service to.")
    tcpport: TcpPort = Field(description="TCP port number for SSH connections.")
    password_login_groups: list[str] = Field(description="Array of group names allowed to authenticate with passwords.")
    passwordauth: bool = Field(description="Whether password authentication is enabled.")
    kerberosauth: bool = Field(description="Whether Kerberos authentication is enabled.")
    tcpfwd: bool = Field(description="Whether TCP forwarding is enabled.")
    compression: bool = Field(description="Whether compression is enabled for SSH connections.")
    sftp_log_level: Literal["", "QUIET", "FATAL", "ERROR", "INFO", "VERBOSE", "DEBUG", "DEBUG2", "DEBUG3"] = Field(
        description="Logging level for SFTP subsystem (empty string means default).",
    )
    sftp_log_facility: Literal[
        "", "DAEMON", "USER", "AUTH", "LOCAL0", "LOCAL1", "LOCAL2", "LOCAL3", "LOCAL4", "LOCAL5", "LOCAL6", "LOCAL7"
    ] = Field(description="Syslog facility for SFTP logging (empty string means default).")
    weak_ciphers: list[Literal["AES128-CBC", "NONE"]] = Field(
        description="Array of weak ciphers to enable for compatibility with legacy clients.",
    )
    options: FullAdmin[Multiline[LongString]] = Field(description="Additional SSH daemon configuration options.")
    privatekey: Multiline[LongString] = Field(description="SSH host private key data.")
    host_dsa_key: Multiline[LongString] | None = Field(description="DSA host private key. `null` if not configured.")
    host_dsa_key_pub: Multiline[LongString] | None = Field(description="DSA host public key. `null` if not configured.")
    host_dsa_key_cert_pub: Multiline[LongString] | None = Field(
        description="DSA host certificate public key. `null` if not configured.",
    )
    host_ecdsa_key: Multiline[LongString] | None = Field(
        description="ECDSA host private key. `null` if not configured.",
    )
    host_ecdsa_key_pub: Multiline[LongString] | None = Field(
        description="ECDSA host public key. `null` if not configured.",
    )
    host_ecdsa_key_cert_pub: Multiline[LongString] | None = Field(
        description="ECDSA host certificate public key. `null` if not configured.",
    )
    host_ed25519_key: Multiline[LongString] | None = Field(
        description="Ed25519 host private key. `null` if not configured.",
    )
    host_ed25519_key_pub: Multiline[LongString] | None = Field(
        description="Ed25519 host public key. `null` if not configured.",
    )
    host_ed25519_key_cert_pub: Multiline[LongString] | None = Field(
        description="Ed25519 host certificate public key. `null` if not configured.",
    )
    host_key: Multiline[LongString] | None = Field(description="Legacy SSH host private key. `null` if not configured.")
    host_key_pub: Multiline[LongString] | None = Field(
        description="Legacy SSH host public key. `null` if not configured.",
    )
    host_rsa_key: Multiline[LongString] | None = Field(description="RSA host private key. `null` if not configured.")
    host_rsa_key_pub: Multiline[LongString] | None = Field(description="RSA host public key. `null` if not configured.")
    host_rsa_key_cert_pub: Multiline[LongString] | None = Field(
        description="RSA host certificate public key. `null` if not configured.",
    )


@model(
    update=True,
    omit=(
        "id",
        "privatekey",
        "host_dsa_key",
        "host_dsa_key_pub",
        "host_dsa_key_cert_pub",
        "host_ecdsa_key",
        "host_ecdsa_key_pub",
        "host_ecdsa_key_cert_pub",
        "host_ed25519_key",
        "host_ed25519_key_pub",
        "host_ed25519_key_cert_pub",
        "host_key",
        "host_key_pub",
        "host_rsa_key",
        "host_rsa_key_pub",
        "host_rsa_key_cert_pub",
    ),
)
class SSHUpdate(SSHEntry):
    """Changes to the SSH service configuration.

    Each of `password_login_groups` is quoted into a `Match Group` line of `sshd_config`.
    A double quote in one would let the caller add directives that `options` is marked to deny.
    """

    password_login_groups: list[Annotated[str, Limits(pattern=r'^[^"]*$')]]


@model
class SSHBindifaceChoicesArgs:
    pass


@model
class SSHBindifaceChoicesResult:
    result: dict[str, str] = Field(description="Result of `interface.choices`.")


@model
class SSHUpdateArgs:
    data: SSHUpdate = Field(description="Updated SSH service configuration.")


@model
class SSHUpdateResult:
    result: SSHEntry = Field(description="The updated SSH service configuration.")
