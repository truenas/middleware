from typing import Literal

from pydantic import Field

from middlewared.api.base import BaseModel

__all__ = [
    "ServiceVerb",
    "ServiceEntry",
    "ServiceReloadArgs",
    "ServiceReloadResult",
    "ServiceRestartArgs",
    "ServiceRestartResult",
    "ServiceStartArgs",
    "ServiceStartResult",
    "ServiceStartedArgs",
    "ServiceStartedResult",
    "ServiceStartedOrEnabledArgs",
    "ServiceStartedOrEnabledResult",
    "ServiceStopArgs",
    "ServiceStopResult",
    "ServiceUpdate",
    "ServiceUpdateArgs",
    "ServiceUpdateResult",
    "ServiceOptions",
    "ServiceControlArgs",
    "ServiceControlResult",
]


ServiceVerb = Literal["START", "STOP", "RESTART", "RELOAD"]


class ServiceEntry(BaseModel):
    id: int = Field(description="Unique identifier for the service.")
    service: str = Field(description="Name of the system service.")
    enable: bool = Field(description="Whether the service is enabled to start on boot.")
    state: str = Field(description="Current state of the service (e.g., 'RUNNING', 'STOPPED').")
    pids: list[int] = Field(description="Array of process IDs associated with this service.")


class ServiceOptions(BaseModel):
    ha_propagate: bool = Field(
        default=True,
        description="Whether to propagate the service operation to the HA peer in a high-availability setup.",
    )
    silent: bool = Field(default=True, description="Return `false` instead of an error if the operation fails.")
    timeout: int | None = Field(
        default=120,
        description="Maximum time in seconds to wait for the service operation to complete. `null` for no timeout.",
    )


class ServiceUpdate(BaseModel):
    enable: bool = Field(description="Whether the service should start on boot.")


class ServiceControlArgs(BaseModel):
    verb: ServiceVerb = Field(description="The service operation to perform.")
    service: str = Field(description="Name of the service to control.")
    options: ServiceOptions = Field(
        default_factory=ServiceOptions,
        description="Options for controlling the service operation behavior.",
    )


class ServiceControlResult(BaseModel):
    result: bool = Field(
        description=(
            'For "START", "RESTART", "RELOAD", indicate whether the service is running after performing the '
            'operation. For "STOP", indicate whether the service was successfully stopped.'
        ),
    )


class ServiceReloadArgs(BaseModel):
    service: str = Field(description="Name of the service to reload.")
    options: ServiceOptions = Field(
        default_factory=ServiceOptions,
        description="Options for controlling the reload operation behavior.",
    )


class ServiceReloadResult(BaseModel):
    result: bool = Field(description="The service is running after reload.")


class ServiceRestartArgs(BaseModel):
    service: str = Field(description="Name of the service to restart.")
    options: ServiceOptions = Field(
        default_factory=ServiceOptions,
        description="Options for controlling the restart operation behavior.",
    )


class ServiceRestartResult(BaseModel):
    result: bool = Field(description="The service is running after the restart.")


class ServiceStartArgs(BaseModel):
    service: str = Field(description="Name of the service to start.")
    options: ServiceOptions = Field(
        default_factory=ServiceOptions,
        description="Options for controlling the start operation behavior.",
    )


class ServiceStartResult(BaseModel):
    result: bool = Field(description="`true` if the service started successfully.")


class ServiceStartedArgs(BaseModel):
    service: str = Field(description="Name of the service to check if running.")


class ServiceStartedResult(BaseModel):
    result: bool = Field(description="Service is running.")


class ServiceStartedOrEnabledArgs(BaseModel):
    service: str = Field(description="Name of the service to check if running or enabled.")


class ServiceStartedOrEnabledResult(BaseModel):
    result: bool = Field(description="Service is running or set to start on boot.")


class ServiceStopArgs(BaseModel):
    service: str = Field(description="Name of the service to stop.")
    options: ServiceOptions = Field(
        default_factory=ServiceOptions,
        description="Options for controlling the stop operation behavior.",
    )


class ServiceStopResult(BaseModel):
    result: bool = Field(description="`true` if the service stopped successfully.")


class ServiceUpdateArgs(BaseModel):
    id_or_name: int | str = Field(description="ID or name of the service to update.")
    service_update: ServiceUpdate = Field(description="Updated configuration for the service.")


class ServiceUpdateResult(BaseModel):
    result: int = Field(description="The service ID.")
