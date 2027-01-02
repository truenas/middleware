# Copyright (c) - iXsystems Inc. dba TrueNAS
#
# Licensed under the terms of the TrueNAS Enterprise License Agreement
# See the file LICENSE.IX for complete terms and conditions


from middlewared.api.base import Field, NonEmptyString, model

from .system_reboot import RebootInfo

__all__ = [
    "FailoverRebootInfoArgs",
    "FailoverRebootInfoResult",
    "FailoverRebootOtherNodeArgs",
    "FailoverRebootOtherNodeResult",
    "FailoverRebootInfoChangedEvent",
]


@model
class FailoverRebootOtherNodeOptions:
    reason: NonEmptyString = Field(default="System upgrade", description="Reason for the system reboot.")
    graceful: bool = Field(
        default=False,
        description=(
            "If set, call `system.reboot` to gracefully reboot the other node. By default, `failover.become_passive` "
            "will be called on the other node to forcefully reboot and simulate a failover event unless there were "
            "changes in the other node's boot environment."
        ),
    )


@model
class FailoverRebootInfoArgs:
    pass


@model
class FailoverRebootInfo:
    this_node: RebootInfo = Field(description="Reboot information for the current node.")
    other_node: RebootInfo | None = Field(
        description="Reboot information for the other node in the failover pair or `null` if not available.",
    )


@model
class FailoverRebootInfoResult:
    result: FailoverRebootInfo


@model
class FailoverRebootOtherNodeArgs:
    options: FailoverRebootOtherNodeOptions = Field(
        default=FailoverRebootOtherNodeOptions(),
        description="Options for rebooting the other node.",
    )


@model
class FailoverRebootOtherNodeResult:
    result: None = Field(description="Returns `null` when the other node reboot is successfully initiated.")


@model
class FailoverRebootInfoChangedEvent:
    id: None = Field(description="Always null.")
    fields: FailoverRebootInfo = Field(description="Event fields.")
