import ipaddress
from typing import Annotated, Literal
from urllib.parse import urlparse

from middlewared.api.base import (
    Field,
    HttpUrl,
    Limits,
    Multiline,
    NonEmptyString,
    model,
)

__all__ = [
    "DockerAddressPool",
    "DockerBackupAppInfo",
    "DockerBackupEntry",
    "DockerBackupMap",
    "DockerEntry",
    "DockerRegistryMirror",
    "DockerUpdateArgs",
    "DockerUpdateResult",
    "DockerStatusArgs",
    "DockerStatusResult",
    "DockerNvidiaPresentArgs",
    "DockerNvidiaPresentResult",
    "DockerBackupArgs",
    "DockerBackupResult",
    "DockerListBackupsArgs",
    "DockerListBackupsResult",
    "DockerRestoreBackupArgs",
    "DockerRestoreBackupResult",
    "DockerDeleteBackupArgs",
    "DockerDeleteBackupResult",
    "DockerBackupToPoolArgs",
    "DockerBackupToPoolResult",
    "DockerEventsAddedEvent",
    "DockerStateChangedEvent",
    "DockerUpdate",
    "DockerStatusInfo",
]


def normalize_base(value: str) -> str:
    network = ipaddress.ip_interface(value).network
    if network.prefixlen in (32, 128):
        raise ValueError("Prefix length of base network cannot be 32 or 128.")
    # Normalize to the canonical network address (host bits masked off) so the value we store,
    # display and hand to Docker matches the network Docker actually allocates from. Docker ignores
    # host bits in a pool base, e.g. 172.17.0.0/12 is treated as 172.16.0.0/12. Normalizing at the
    # model boundary (before docker.update validation and change detection) also prevents a spurious
    # address_pools change when the same pool is re-submitted in a non-canonical form.
    return str(network)


@model
class DockerAddressPool:
    base: Annotated[str, normalize_base] = Field(
        description="Base network for the pool. Host bits are ignored, and the value is stored as its "
        "canonical network address (e.g. `172.17.0.0/12` is stored as `172.16.0.0/12`) which is the "
        "range subnets are actually allocated from."
    )
    size: Annotated[int, Limits(ge=1)] = Field(description="Subnet size for networks allocated from this pool.")

    def verify(self) -> None:
        version = ipaddress.ip_interface(self.base).version
        if version == 4 and self.size > 32:
            raise ValueError("Size must be <= 32 for IPv4.")
        elif version == 6 and self.size > 128:
            raise ValueError("Size must be <= 128 for IPv6.")


@model
class DockerRegistryMirror:
    url: HttpUrl = Field(description="URL of the registry mirror.")
    insecure: bool = Field(description="Whether the registry mirror uses an insecure (HTTP) connection.")


@model
class DockerEntry:
    id: int = Field(description="Unique identifier for the Docker configuration.")
    enable_image_updates: bool = Field(description="Whether automatic Docker image updates are enabled.")
    dataset: NonEmptyString | None = Field(description="ZFS dataset used for Docker data storage or `null`.")
    pool: NonEmptyString | None = Field(description="Storage pool used for Docker or `null` if not configured.")
    nvidia: bool = Field(hidden=True, description="Whether NVIDIA GPU support is enabled for containers.")
    address_pools: list[DockerAddressPool] = Field(
        description="Array of network address pools for container networking.",
    )
    cidr_v6: str = Field(description="IPv6 CIDR block for Docker container networking.")
    registry_mirrors: list[DockerRegistryMirror] = Field(description="Array of registry mirrors.")


def validate_cidr_v6(value: str) -> str:
    interface = ipaddress.ip_interface(value)
    if interface.version != 6:
        raise ValueError("cidr_v6 must be an IPv6 address.")
    if interface.network.prefixlen == 128:
        raise ValueError("Prefix length of cidr_v6 network cannot be 128.")
    return str(interface)


def validate_registry_mirrors(value: list[DockerRegistryMirror]) -> list[DockerRegistryMirror]:
    for mirror in value:
        if urlparse(mirror.url).scheme == "http" and not mirror.insecure:
            raise ValueError(f'Registry mirror URL that starts with "http://" must be marked as insecure: {mirror.url}')
    return value


@model(update=True, omit=("id", "dataset"))
class DockerUpdate(DockerEntry):
    address_pools: list[DockerAddressPool] = Field(
        description="Array of network address pools for container networking.",
    )
    cidr_v6: Annotated[str, validate_cidr_v6] = Field(description="IPv6 CIDR block for Docker container networking.")
    migrate_applications: bool = Field(description="Whether to migrate existing applications when changing pools.")
    registry_mirrors: Annotated[list[DockerRegistryMirror], validate_registry_mirrors] = Field(
        description="Array of registry mirrors."
    )

    def verify(self) -> None:
        if self.migrate_applications is True and not self.pool:
            raise ValueError("Pool is required when migrating applications.")


@model
class DockerUpdateArgs:
    docker_update: DockerUpdate = Field(description="Docker update arguments.")


@model
class DockerUpdateResult:
    result: DockerEntry = Field(description="The updated Docker configuration.")


@model
class DockerStatusArgs:
    pass


@model
class DockerStatusInfo:
    description: Multiline[str] = Field(description="Human-readable description of the current Docker service status.")
    status: Literal[
        "PENDING",
        "RUNNING",
        "STOPPED",
        "INITIALIZING",
        "STOPPING",
        "UNCONFIGURED",
        "FAILED",
        "MIGRATING",
        "MIGRATION_FAILED",
    ] = Field(description="Current state of the Docker service.")


@model
class DockerStatusResult:
    result: DockerStatusInfo = Field(description="Current Docker service status information.")


@model
class DockerNvidiaPresentArgs:
    pass


@model
class DockerNvidiaPresentResult:
    result: bool = Field(
        description="Returns `true` if NVIDIA GPU hardware is present and supported, `false` otherwise.",
    )


@model
class DockerBackupArgs:
    backup_name: NonEmptyString | None = Field(
        default=None,
        description="Name for the backup or `null` to generate a timestamp-based name.",
    )


@model
class DockerBackupResult:
    result: NonEmptyString = Field(description="Name of the created backup.")


@model
class DockerListBackupsArgs:
    pass


@model
class DockerBackupAppInfo:
    id: NonEmptyString = Field(description="Unique identifier of the application.")
    name: NonEmptyString = Field(description="Human-readable name of the application.")
    state: NonEmptyString = Field(description="Current running state of the application.")


@model
class DockerBackupEntry:
    name: NonEmptyString = Field(description="Name of the backup.")
    apps: list[DockerBackupAppInfo] = Field(description="Array of applications included in this backup.")
    snapshot_name: NonEmptyString = Field(description="ZFS snapshot name associated with this backup.")
    created_on: NonEmptyString = Field(description="Timestamp when the backup was created.")
    backup_path: NonEmptyString = Field(description="Filesystem path where the backup is stored.")


type DockerBackupMap = dict[str, DockerBackupEntry]


@model
class DockerListBackupsResult:
    result: DockerBackupMap = Field(description="Object mapping backup names to their detailed information.")


@model
class DockerRestoreBackupArgs:
    backup_name: NonEmptyString = Field(description="Name of the backup to restore.")


@model
class DockerRestoreBackupResult:
    result: None = Field(description="Returns `null` when the backup restore is successfully started.")


@model
class DockerDeleteBackupArgs:
    backup_name: NonEmptyString = Field(description="Name of the backup to delete.")


@model
class DockerDeleteBackupResult:
    result: None = Field(description="Returns `null` when the backup is successfully deleted.")


@model
class DockerBackupToPoolArgs:
    target_pool: NonEmptyString = Field(description="Name of the storage pool to backup Docker data to.")


@model
class DockerBackupToPoolResult:
    result: None = Field(description="Returns `null` when the pool backup is successfully started.")


@model
class DockerEventsAddedEvent:
    id: str = Field(description="App name.")
    fields: dict = Field(description="Event fields.")


@model
class DockerStateChangedEvent:
    fields: DockerStatusInfo = Field(description="Event fields.")
