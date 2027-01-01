from middlewared.api.base import (
    Field,
    NonEmptyString,
    model,
)

__all__ = [
    "FailoverEntry",
    "FailoverBecomePassiveArgs",
    "FailoverBecomePassiveResult",
    "FailoverGetIpsArgs",
    "FailoverGetIpsResult",
    "FailoverLicensedArgs",
    "FailoverLicensedResult",
    "FailoverNodeArgs",
    "FailoverNodeResult",
    "FailoverStatusArgs",
    "FailoverStatusResult",
    "FailoverSyncFromPeerArgs",
    "FailoverSyncFromPeerResult",
    "FailoverSyncToPeerArgs",
    "FailoverSyncToPeerResult",
    "FailoverUpdateArgs",
    "FailoverUpdateResult",
    "FailoverUpgradeArgs",
    "FailoverUpgradeResult",
    "FailoverStatusChangedEvent",
]


@model
class FailoverEntry:
    id: int = Field(description="Unique identifier for the failover configuration.")
    disabled: bool = Field(description="When true, HA will be administratively disabled.")
    timeout: int = Field(
        description=(
            "The time to WAIT (in seconds) until a failover occurs when a network event occurs on an interface that is "
            "marked critical for failover AND HA is enabled and working appropriately. The default time to wait is 2 "
            "seconds.\n"
            "\n"
            "**NOTE: This setting does NOT effect the `disabled` parameter.**"
        ),
    )


@model
class FailoverSyncToPeer:
    reboot: bool = Field(default=False, description="Reboot the other controller after syncing.")


@model(update=True, omit=("id",))
class FailoverUpdate(FailoverEntry):
    timeout: int = Field(
        ge=0,
        le=120,
        description=(
            "The time to WAIT (in seconds) until a failover occurs when a network event occurs on an interface that is "
            "marked critical for failover AND HA is enabled and working appropriately. The default time to wait is 2 "
            "seconds.\n"
            "\n"
            "Maximum is 120 seconds. This value is used to derive the VRRPv3 advertisement interval, which cannot "
            "exceed 40.95 seconds (RFC 5798 section 5.2.7).\n"
            "\n"
            "**NOTE: This setting does NOT effect the `disabled` parameter.**"
        ),
    )


@model
class FailoverUpgrade:
    train: NonEmptyString | None = Field(
        default=None,
        description="Update train to use for the upgrade or `null` for default.",
    )
    version: str | None = Field(default=None, description="Specific version to upgrade to or `null` for latest.")
    resume: bool = Field(
        default=False,
        description=(
            "Should be set to `true` if a previous call to this method returned a `CallError` with `errno=EAGAIN` "
            "meaning that an upgrade can be performed with a warning and that warning is accepted. In that case, you "
            "also have to set `resume_manual` to `true` if a previous call to this method was performed using update "
            "file upload."
        ),
    )
    resume_manual: bool = Field(default=False, description="Whether to resume a manual upgrade operation.")


@model
class FailoverBecomePassiveArgs:
    pass


@model
class FailoverBecomePassiveResult:
    result: None = Field(description="Returns `null` when the node successfully becomes passive.")


@model
class FailoverGetIpsArgs:
    pass


@model
class FailoverGetIpsResult:
    result: list[str] = Field(description="Array of IP addresses configured for failover.")


@model
class FailoverLicensedArgs:
    pass


@model
class FailoverLicensedResult:
    result: bool = Field(
        description="Returns `true` if the system is licensed for high availability, `false` otherwise.",
    )


@model
class FailoverNodeArgs:
    pass


@model
class FailoverNodeResult:
    result: str = Field(description="Identifier of the current failover node (A or B).")


@model
class FailoverStatusArgs:
    pass


@model
class FailoverStatusResult:
    result: str = Field(description="Current status of the failover system.")


@model
class FailoverSyncFromPeerArgs:
    pass


@model
class FailoverSyncFromPeerResult:
    result: None = Field(description="Returns `null` when the sync from peer operation is successfully started.")


@model
class FailoverSyncToPeerArgs:
    options: FailoverSyncToPeer = Field(
        default=FailoverSyncToPeer(),
        description="Options for syncing configuration to the peer node.",
    )


@model
class FailoverSyncToPeerResult:
    result: None = Field(description="Returns `null` when the sync to peer operation is successfully started.")


@model
class FailoverUpdateArgs:
    data: FailoverUpdate = Field(description="Updated failover configuration data.")


@model
class FailoverUpdateResult:
    result: FailoverEntry = Field(description="The updated failover configuration.")


@model
class FailoverUpgradeArgs:
    failover_upgrade: FailoverUpgrade = Field(
        default=FailoverUpgrade(),
        description="Failover upgrade configuration options.",
    )


@model
class FailoverUpgradeResult:
    result: bool = Field(description="Returns `true` when the failover upgrade is successfully initiated.")


@model
class FailoverStatusChangedEvent:
    fields: "FailoverStatusChangedEventFields" = Field(description="Event fields.")


@model
class FailoverStatusChangedEventFields:
    status: str = Field(description="Current status of the failover system.")
