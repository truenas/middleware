from typing import Any, Literal

from middlewared.api.base import (
    Field,
    FullAdmin,
    Multiline,
    NonEmptyString,
    NonNegativeInt,
    NotRequired,
    PositiveInt,
    Secret,
    model,
)

__all__ = [
    "EmptyDict",
    "SyslogServer",
    "SystemAdvancedEntry",
    "SystemAdvancedGetGpuPciChoicesArgs",
    "SystemAdvancedGetGpuPciChoicesResult",
    "SystemAdvancedLoginBannerArgs",
    "SystemAdvancedLoginBannerResult",
    "SystemAdvancedSedGlobalPasswordArgs",
    "SystemAdvancedSedGlobalPasswordResult",
    "SystemAdvancedSedGlobalPasswordIsSetArgs",
    "SystemAdvancedSedGlobalPasswordIsSetResult",
    "SystemAdvancedSerialPortChoicesArgs",
    "SystemAdvancedSerialPortChoicesResult",
    "SystemAdvancedSyslogCertificateAuthorityChoicesArgs",
    "SystemAdvancedSyslogCertificateAuthorityChoicesResult",
    "SystemAdvancedSyslogCertificateChoicesArgs",
    "SystemAdvancedSyslogCertificateChoicesResult",
    "SystemAdvancedUpdate",
    "SystemAdvancedUpdateArgs",
    "SystemAdvancedUpdateResult",
    "SystemAdvancedUpdateGpuPciIdsArgs",
    "SystemAdvancedUpdateGpuPciIdsResult",
    "SystemAdvancedNvidiaPresentArgs",
    "SystemAdvancedNvidiaPresentResult",
]


@model
class SyslogServer:
    host: str = Field(
        description=(
            "Remote syslog server DNS hostname or IP address.\n"
            "\n"
            "Nonstandard port numbers can be used by appending a colon and port number to the hostname, like "
            "mysyslogserver:1928.\n"
            "\n"
            "Port 514 is used by default for TCP and UDP transports as per RFC3164; port 6514 is used by default for "
            "TLS transport as per RFC5425."
        ),
    )
    transport: Literal["UDP", "TCP", "TLS"] = Field(
        default="UDP",
        description="Transport Protocol for the remote system log server connection.",
    )
    tls_certificate: int | None = Field(
        default=None,
        description=(
            'Applies only if `transport` is "TLS".\n'
            "\n"
            "ID of the local certificate to send for mutual TLS (mTLS) connections. `null` indicates one-way TLS in "
            "which only the server identified by `host` will need to provide a certificate."
        ),
    )


@model
class SystemAdvancedEntry:
    id: int = Field(description="Placeholder identifier.  Not used as there is only one.")
    advancedmode: bool = Field(
        description="Enable advanced mode to show additional configuration options in the web interface.",
    )
    autotune: bool = Field(
        description="Execute autotune script which attempts to optimize the system based on the installed hardware.",
    )
    kdump_enabled: bool = Field(description="Enable kernel crash dumps for debugging system crashes.")
    boot_scrub: PositiveInt = Field(description="Number of days between automatic boot pool scrubs.")
    consolemenu: bool = Field(description="Enable console menu. Default to standard login in the console if disabled.")
    consolemsg: bool = Field(
        description="Deprecated: Please use `consolemsg` attribute in the `system.general` plugin instead.",
    )
    debugkernel: bool = Field(description="Enable debug kernel for additional logging and debugging capabilities.")
    fqdn_syslog: bool = Field(description="Include the full domain name in syslog messages.")
    motd: Multiline[str] = Field(description="Message of the day displayed after login.")
    login_banner: Multiline[str] = Field(max_length=4096, description="Banner message displayed before login prompt.")
    powerdaemon: bool = Field(description="Enable the power management daemon for automatic power management.")
    serialconsole: bool = Field(description="Enable serial console access.")
    serialport: str = Field(description="Serial port device for console access.")
    anonstats_token: str = Field(description="Token used for anonymous statistics reporting.")
    serialspeed: Literal["9600", "19200", "38400", "57600", "115200"] = Field(
        description="Baud rate for serial console communication.",
    )
    overprovision: NonNegativeInt | None = Field(
        description="Percentage of SSD overprovisioning to reserve for wear leveling.",
    )
    traceback: bool = Field(description="Enable generation and saving of tracebacks for debugging.")
    uploadcrash: bool = Field(description="Automatically upload crash reports to iXsystems for analysis.")
    anonstats: bool = Field(description="Enable anonymous usage statistics reporting to help improve TrueNAS.")
    sed_user: Literal["USER", "MASTER"] = Field(
        description="SED (Self-Encrypting Drive) user type for drive encryption.",
    )
    sysloglevel: Literal["F_EMERG", "F_ALERT", "F_CRIT", "F_ERR", "F_WARNING", "F_NOTICE", "F_INFO", "F_DEBUG"] = Field(
        description="Minimum log level for syslog messages. F_EMERG is most critical, F_DEBUG is least critical.",
    )
    syslogservers: list[SyslogServer] = Field(
        default=[],
        max_length=2,
        description="Configurations for up to two remote syslog servers.",
    )
    syslog_audit: bool = Field(
        default=NotRequired,
        description="The remote syslog server(s) will also receive audit messages.",
    )
    isolated_gpu_pci_ids: list[str] = Field(
        description="List of GPU PCI IDs to isolate from the host system for VM passthrough.",
    )
    kernel_extra_options: FullAdmin[str] = Field(
        description="Additional kernel boot parameters to pass to the Linux kernel.",
    )
    nvidia: bool = Field(description="Whether NVIDIA GPU support is enabled.")


@model(update=True, omit=("id", "anonstats_token", "isolated_gpu_pci_ids"))
class SystemAdvancedUpdate(SystemAdvancedEntry):
    syslogservers: list[SyslogServer] = Field(
        default=[],
        max_length=2,
        description=(
            "Configurations for up to two remote syslog servers.\n"
            "\n"
            "**If provided, will overwrite the entire array in the existing entry.**"
        ),
    )
    sed_passwd: Secret[str] = Field(description="Password for SED (Self-Encrypting Drive) global unlock.")


@model
class SystemAdvancedGetGpuPciChoicesArgs:
    pass


@model
class SystemAdvancedGetGpuPciChoicesResult:
    result: dict[str, Any] = Field(description="Available GPU PCI devices that can be isolated for VM passthrough.")


@model
class SystemAdvancedLoginBannerArgs:
    pass


@model
class SystemAdvancedLoginBannerResult:
    result: Multiline[str] = Field(description="Current login banner message.")


@model
class SystemAdvancedSedGlobalPasswordArgs:
    pass


@model
class SystemAdvancedSedGlobalPasswordResult:
    result: Secret[str] = Field(description="Current SED global password (masked for security).")


@model
class SystemAdvancedSedGlobalPasswordIsSetArgs:
    pass


@model
class SystemAdvancedSedGlobalPasswordIsSetResult:
    result: bool = Field(description="Whether a SED global password has been configured.")


@model
class SystemAdvancedSerialPortChoicesArgs:
    pass


@model
class SystemAdvancedSerialPortChoicesResult:
    result: dict[str, str] = Field(description="Available serial ports for console configuration.")


@model
class SystemAdvancedSyslogCertificateAuthorityChoicesArgs:
    pass


@model
class EmptyDict:
    pass


@model
class SystemAdvancedSyslogCertificateAuthorityChoicesResult:
    result: EmptyDict = Field(description="Available certificate authorities for syslog TLS (currently empty).")


@model
class SystemAdvancedSyslogCertificateChoicesArgs:
    pass


@model
class SystemAdvancedSyslogCertificateChoicesResult:
    result: dict[int, NonEmptyString] = Field(description="IDs of certificates mapped to their names.")


@model
class SystemAdvancedUpdateArgs:
    data: SystemAdvancedUpdate = Field(description="Updated system advanced configuration data.")


@model
class SystemAdvancedUpdateResult:
    result: SystemAdvancedEntry = Field(description="The updated system advanced configuration.")


@model
class SystemAdvancedUpdateGpuPciIdsArgs:
    data: list[str] = Field(description="List of GPU PCI IDs to isolate for VM passthrough.")


@model
class SystemAdvancedUpdateGpuPciIdsResult:
    result: None


@model
class SystemAdvancedNvidiaPresentArgs:
    pass


@model
class SystemAdvancedNvidiaPresentResult:
    result: bool = Field(description="Whether a non-isolated NVIDIA GPU is present in the system.")
