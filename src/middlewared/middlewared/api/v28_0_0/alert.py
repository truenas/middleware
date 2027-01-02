from datetime import datetime
from typing import Any, Literal, TypeAlias

from middlewared.api.base import (
    Field,
    LongString,
    Multiline,
    NotRequired,
    model,
)

__all__ = [
    "AlertDismissArgs",
    "AlertListArgs",
    "AlertDismissResult",
    "AlertListResult",
    "AlertListCategoriesArgs",
    "AlertListCategoriesOptions",
    "AlertCategory",
    "AlertCategoryClass",
    "AlertListCategoriesResult",
    "AlertListPoliciesArgs",
    "AlertListPoliciesResult",
    "AlertRestoreArgs",
    "AlertRestoreResult",
    "AlertClassConfiguration",
    "AlertClassesEntry",
    "AlertClassesUpdate",
    "AlertClassesUpdateArgs",
    "AlertClassesUpdateResult",
    "Alert",
    "AlertListAddedEvent",
    "AlertListChangedEvent",
    "AlertListRemovedEvent",
    "AlertLevel",
]

AlertLevel: TypeAlias = Literal["INFO", "NOTICE", "WARNING", "ERROR", "CRITICAL", "ALERT", "EMERGENCY"]


@model
class Alert:
    uuid: str = Field(description="Unique identifier for the alert.")
    source: str = Field(description="Source component that generated the alert.")
    klass: str = Field(description="Alert class identifier for categorization.")
    args: Any = Field(description="Arguments and parameters specific to the alert type.")
    node: str = Field(description="Node identifier in HA systems or hostname for single-node systems.")
    key: LongString = Field(description="Unique key used for alert deduplication and identification.")
    datetime_: datetime = Field(api_name="datetime", description="Timestamp when the alert was first created.")
    last_occurrence: datetime = Field(description="Timestamp of the most recent occurrence of this alert.")
    dismissed: bool = Field(description="Whether the alert has been manually dismissed by a user.")
    mail: Any = Field(description="Email notification configuration and status for this alert.")
    text: Multiline[LongString] = Field(description="Human-readable description of the alert.")
    id: str = Field(description="Alert identifier used for API operations.")
    level: str = Field(description="Severity level of the alert (INFO, WARNING, ERROR, etc.).")
    formatted: Multiline[LongString] | None = Field(description="Formatted alert message with HTML.")
    one_shot: bool = Field(description="Whether this alert will not be dismissed automatically.")


@model
class AlertCategoryClass:
    id: str = Field(description="Unique identifier for the alert class.")
    title: str = Field(description="Human-readable title for the alert class.")
    level: str = Field(description="Default severity level for alerts in this class.")
    proactive_support: bool = Field(description="Whether this alert class is included in proactive support monitoring.")


@model
class AlertCategory:
    id: str = Field(description="Unique identifier for the alert category.")
    title: str = Field(description="Human-readable title for the alert category.")
    classes: list[AlertCategoryClass] = Field(description="Array of alert classes within this category.")


@model
class AlertClassConfiguration:
    level: AlertLevel = Field(default=NotRequired, description="Severity level for alerts of this class.")
    policy: Literal["IMMEDIATELY", "HOURLY", "DAILY", "NEVER"] = Field(
        default=NotRequired,
        description=(
            "Notification policy for alerts of this class.\n"
            "\n"
            "* `IMMEDIATELY`: Send notifications as soon as alerts occur\n"
            "* `HOURLY`: Batch notifications and send hourly\n"
            "* `DAILY`: Batch notifications and send daily\n"
            "* `NEVER`: Do not send notifications for this alert class"
        ),
    )
    proactive_support: bool = Field(
        default=NotRequired,
        description="Whether to include alerts of this class in proactive support reporting.",
    )


@model
class AlertClassesEntry:
    id: int = Field(description="Unique identifier for the alert classes configuration.")
    classes: dict[str, AlertClassConfiguration] = Field(
        description="Object mapping alert class names to their configuration settings.",
    )


@model(update=True, omit=("id",))
class AlertClassesUpdate(AlertClassesEntry):
    pass


@model
class AlertDismissArgs:
    uuid: str = Field(description="UUID of the alert to dismiss.")


@model
class AlertDismissResult:
    result: None = Field(description="Returns `null` when the alert is successfully dismissed.")


@model
class AlertListArgs:
    pass


@model
class AlertListResult:
    result: list[Alert] = Field(description="Array of all current alerts in the system.")


@model
class AlertListCategoriesOptions:
    include_all_products: bool = Field(
        default=False,
        description=(
            "Include every alert class, including those that do not apply to this system's hardware or license."
        ),
    )
    include_hidden_classes: bool = Field(default=False, description="Include hidden alert classes.")


@model
class AlertListCategoriesArgs:
    options: AlertListCategoriesOptions = Field(default=AlertListCategoriesOptions(), description="List options.")


@model
class AlertListCategoriesResult:
    result: list[AlertCategory] = Field(description="Array of available alert categories and their classes.")


@model
class AlertListPoliciesArgs:
    pass


@model
class AlertListPoliciesResult:
    result: list[str] = Field(description="Array of available notification policies for alert classes.")


@model
class AlertRestoreArgs:
    uuid: str = Field(description="UUID of the dismissed alert to restore.")


@model
class AlertRestoreResult:
    result: None = Field(description="Returns `null` when the alert is successfully restored.")


@model
class AlertClassesUpdateArgs:
    alert_class_update: AlertClassesUpdate = Field(description="Updated alert class configuration settings.")


@model
class AlertClassesUpdateResult:
    result: AlertClassesEntry = Field(description="The updated alert classes configuration.")


@model
class AlertListAddedEvent:
    id: int = Field(description="Event identifier for the added alert.")
    fields: Alert = Field(description="Complete alert data for the newly added alert.")


@model
class AlertListChangedEvent:
    id: int = Field(description="Event identifier for the changed alert.")
    fields: Alert = Field(description="Updated alert data with changes.")


@model
class AlertListRemovedEvent:
    id: int = Field(description="Event identifier for the removed alert.")
