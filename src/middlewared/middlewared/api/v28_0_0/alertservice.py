from middlewared.api.base import Field, NonEmptyString, model

from .alert import AlertLevel
from .alertservice_attributes import AlertServiceAttributes

__all__ = [
    "AlertServiceCreate",
    "AlertServiceEntry",
    "AlertServiceCreateArgs",
    "AlertServiceUpdateArgs",
    "AlertServiceDeleteArgs",
    "AlertServiceTestArgs",
    "AlertServiceCreateResult",
    "AlertServiceUpdateResult",
    "AlertServiceDeleteResult",
    "AlertServiceTestResult",
]


@model
class AlertServiceCreate:
    name: NonEmptyString = Field(description="Human-readable name for the alert service.")
    attributes: AlertServiceAttributes = Field(
        description="Service-specific configuration attributes (credentials, endpoints, etc.).",
    )
    level: AlertLevel = Field(
        description="Minimum alert severity level that triggers notifications through this service.",
    )
    enabled: bool = Field(default=True, description="Whether the alert service is active and will send notifications.")


@model
class AlertServiceEntry(AlertServiceCreate):
    id: int = Field(description="Unique identifier for the alert service.")
    type__title: str = Field(description="Human-readable title for the alert service type.")


@model
class AlertServiceCreateArgs:
    alert_service_create: AlertServiceCreate = Field(
        description="Alert service configuration data for the new service.",
    )


@model
class AlertServiceUpdateArgs:
    id: int = Field(description="ID of the alert service to update.")
    alert_service_update: AlertServiceCreate = Field(description="Updated alert service configuration data.")


@model
class AlertServiceDeleteArgs:
    id: int = Field(description="ID of the alert service to delete.")


@model
class AlertServiceTestArgs:
    alert_service_create: AlertServiceCreate = Field(
        description="Alert service configuration to test for connectivity and functionality.",
    )


@model
class AlertServiceCreateResult:
    result: AlertServiceEntry = Field(description="The created alert service configuration.")


@model
class AlertServiceUpdateResult:
    result: AlertServiceEntry = Field(description="The updated alert service configuration.")


@model
class AlertServiceDeleteResult:
    result: bool = Field(description="Returns `true` when the alert service is successfully deleted.")


@model
class AlertServiceTestResult:
    result: bool = Field(description="Returns `true` if the alert service test was successful.")
