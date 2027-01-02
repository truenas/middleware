from typing import Any, Literal, TypeAlias

from middlewared.api.base import (
    Field,
    FullAdmin,
    LongString,
    Multiline,
    NonEmptyString,
    Secret,
    model,
    single_argument_result,
)

from .catalog import CatalogAppInfo
from .filesystem_compatibility import FilesystemCompatibilityPathConsumer

__all__ = [
    "AppCategoriesArgs",
    "AppCategoriesResult",
    "AppSimilarArgs",
    "AppSimilarResult",
    "AppAvailableItem",
    "AppEntry",
    "AppCreate",
    "AppOptions",
    "AppPathCompatibilityChecksArgs",
    "AppPathCompatibilityChecksResult",
    "AppCreateArgs",
    "AppCreateResult",
    "AppUpdateArgs",
    "AppUpdateResult",
    "AppDeleteArgs",
    "AppDeleteResult",
    "AppConfigArgs",
    "AppConfigResult",
    "AppConvertToCustomArgs",
    "AppConvertToCustomResult",
    "AppStopArgs",
    "AppStopResult",
    "AppStartArgs",
    "AppStartResult",
    "AppRedeployArgs",
    "AppRedeployResult",
    "AppOutdatedDockerImagesArgs",
    "AppOutdatedDockerImagesResult",
    "AppPullImages",
    "AppPullImagesArgs",
    "AppPullImagesResult",
    "AppCertificate",
    "AppCertificateChoices",
    "AppCertificateChoicesArgs",
    "AppCertificateChoicesResult",
    "AppContainerIDOptions",
    "AppContainerIdsArgs",
    "AppContainerIdsResult",
    "AppContainerConsoleChoicesArgs",
    "AppContainerConsoleChoicesResult",
    "AppContainerResponse",
    "AppGPUResponse",
    "AppGpuChoicesArgs",
    "AppGpuChoicesResult",
    "ContainerDetails",
    "GPU",
    "AppIpChoices",
    "AppIpChoicesArgs",
    "AppIpChoicesResult",
    "AppRollbackOptions",
    "AppUsedPortsArgs",
    "AppUsedPortsResult",
    "AppUsedHostIpsArgs",
    "AppUsedHostIpsResult",
    "AppAvailableSpaceArgs",
    "AppAvailableSpaceResult",
    "AppUpgradeSummary",
    "AppVersionInfo",
    "AppRollbackArgs",
    "AppDelete",
    "AppUpdate",
    "AppUpgradeBulkEntry",
    "AppBulkUpgradeJobResult",
    "AppRollbackResult",
    "AppRollbackVersionsArgs",
    "AppRollbackVersionsResult",
    "AppUpgradeArgs",
    "AppUpgradeResult",
    "AppUpgradeSummaryArgs",
    "AppUpgradeSummaryResult",
    "AppContainerLogsFollowTailEventSourceArgs",
    "AppContainerLogsFollowTailEventSourceEvent",
    "AppStatsEventSourceArgs",
    "AppStatsEventSourceEvent",
    "AppLatestItem",
    "AppUpgradeBulkArgs",
    "AppUpgradeBulkResult",
    "AppUpgradeOptions",
    "AppUpgradeSummaryOptions",
]


CONTAINER_STATES: TypeAlias = Literal["crashed", "created", "exited", "running", "starting"]


@model
class HostPorts:
    host_port: int = Field(description="The port number on the host system.")
    host_ip: str = Field(description="The IP address on the host system that the port is bound to.")


@model
class UsedPorts:
    container_port: int = Field(description="The port number inside the container.")
    protocol: str = Field(examples=["tcp", "udp"], description="The network protocol used.")
    host_ports: list[HostPorts] = Field(description="Array of host port mappings for this container port.")


@model
class AppVolumes:
    source: str = Field(description="The source path or volume name on the host system.")
    destination: str = Field(description="The mount path inside the container.")
    mode: str = Field(description="The mount mode (e.g., 'rw' for read-write, 'ro' for read-only).")
    type_: str = Field(api_name="type", examples=["bind", "volume"], description="The volume type.")


@model
class AppContainerDetails:
    id: str = Field(description="Unique identifier for the container.")
    service_name: str = Field(description="Name of the service this container provides.")
    image: str = Field(description="Docker image name and tag used by this container.")
    port_config: list[UsedPorts] = Field(description="Array of port mappings for this container.")
    state: CONTAINER_STATES = Field(description="Current state of the container.")
    volume_mounts: list[AppVolumes] = Field(description="Array of volume mounts configured for this container.")


@model(unknown="keep")
class AppNetworks:
    Name: str = Field(description="The name of the Docker network.")
    Id: str = Field(description="Unique identifier for the Docker network.")
    Labels: dict = Field(description="Key-value pairs of labels associated with the network.")


@model
class AppActiveWorkloads:
    containers: int = Field(description="Total number of containers currently running for this application.")
    used_ports: list[UsedPorts] = Field(description="Array of all port mappings used by the application.")
    used_host_ips: list[str] = Field(description="Array of host IP addresses in use by the application.")
    container_details: list[AppContainerDetails] = Field(
        description="Detailed information about each container in the application.",
    )
    volumes: list[AppVolumes] = Field(description="Array of all volume mounts used by the application.")
    images: list[NonEmptyString] = Field(description="Array of Docker image names used by the application.")
    networks: list[AppNetworks] = Field(description="Array of Docker networks associated with the application.")


@model
class AppEntry:
    name: NonEmptyString = Field(description="The display name of the application.")
    id: NonEmptyString = Field(description="Unique identifier for the application instance.")
    state: Literal["CRASHED", "DEPLOYING", "ERROR", "RUNNING", "STOPPED", "STOPPING"] = Field(
        description=(
            "Current operational state of the application. `ERROR` means the application's on-disk data could "
            "not be read, in which case the only operation it supports is deletion."
        ),
    )
    error_reason: Literal["METADATA_MISSING", "METADATA_UNREADABLE", "METADATA_INCOMPLETE"] | None = Field(
        default=None,
        description=(
            "Why the application is in the `ERROR` state, or `null` if it is not. `METADATA_MISSING` means its "
            "metadata file is absent, `METADATA_UNREADABLE` that the file could not be read or parsed, and "
            "`METADATA_INCOMPLETE` that it was read but does not describe the application - a key it cannot "
            "be rendered without is absent, or one it holds cannot be interpreted."
        ),
    )
    upgrade_available: bool = Field(description="Whether a newer version of the application is available for upgrade.")
    latest_version: NonEmptyString | None = Field(
        description="The latest available version string, or `null` if unable to determine latest version.",
    )
    latest_app_version: NonEmptyString | None = Field(
        description="The latest application version string, or `null` if unable to determine latest version.",
    )
    image_updates_available: bool = Field(
        description="Whether newer Docker images are available for the containers in this application.",
    )
    custom_app: bool = Field(description="Whether this is a custom application (`true`) or from a catalog (`false`).")
    migrated: bool = Field(description="Whether this application has been migrated from kubernetes.")
    human_version: NonEmptyString | None = Field(
        description="Human-readable version string for display purposes. `null` if the state is `ERROR`.",
    )
    version: NonEmptyString | None = Field(
        description=(
            "Technical version identifier of the currently installed application. `null` if the state is `ERROR`."
        ),
    )
    metadata: dict = Field(
        description="Application metadata including description, category, and other catalog information.",
    )
    active_workloads: AppActiveWorkloads = Field(
        description="Information about the running containers, ports, and resources used by this application.",
    )
    notes: Multiline[LongString] | None = Field(
        description="User-provided notes or comments about this application instance.",
    )
    action_required: bool = Field(
        description=(
            "Whether this application requires user action (e.g., configuration migration or deprecation handling)."
        ),
    )
    portals: dict = Field(description="Web portals and access points provided by the application (URLs, ports, etc.).")
    version_details: dict | None = Field(
        default=None,
        description="Detailed version information including changelog and upgrade notes. `null` if not available.",
    )
    config: dict | None = Field(
        default=None,
        description="Current configuration values for the application. `null` if configuration is not requested.",
    )


@model
class AppCreate:
    custom_app: bool = Field(
        default=False,
        description="Whether to create a custom application (`true`) or install from catalog (`false`).",
    )
    values: Secret[dict] = Field(
        default_factory=dict,
        description="Configuration values for the application installation.",
    )
    custom_compose_config: FullAdmin[Secret[dict]] = Field(
        default_factory=dict,
        description="Docker Compose configuration as a structured object for custom applications.",
    )
    custom_compose_config_string: FullAdmin[Secret[Multiline[LongString]]] = Field(
        default="",
        description="Docker Compose configuration as a YAML string for custom applications.",
    )
    catalog_app: str | None = Field(
        default=None,
        description="Name of the catalog application to install. Required when `custom_app` is `false`.",
    )
    app_name: str = Field(
        examples=["abc123", "abc", "abcd-1232"],
        pattern="^[a-z]([-a-z0-9]*[a-z0-9])?$",
        min_length=1,
        max_length=40,
        description=(
            "Application name must have the following:\n"
            "\n"
            "* Lowercase alphanumeric characters can be specified.\n"
            "* Name must start with an alphabetic character and can end with alphanumeric character.\n"
            "* Hyphen '-' is allowed but not as the first or last character."
        ),
    )
    train: NonEmptyString = Field(
        default="stable",
        examples=["stable", "enterprise"],
        description="The catalog train to install from.",
    )
    version: NonEmptyString = Field(
        default="latest",
        examples=["latest", "1.2.3"],
        description="The version of the application to install.",
    )


@model
class AppOptions:
    force_path_conflicts: bool = Field(
        default=True,  # FIXME: Set to False when UI part is ready
        description="Proceed even if the path is also used by another conflicting consumer. Without it, such a path is "
        "rejected and the conflicting consumers are named.",
    )


@model
class AppCreateArgs:
    app_create: AppCreate = Field(description="AppCreate parameters.")
    options: AppOptions = Field(default=AppOptions(), description="Options for the path the app uses.")


@model
class AppCreateResult:
    result: AppEntry = Field(description="The newly created application entry with all configuration details.")


@model
class AppUpdate:
    values: Secret[dict] = Field(
        default_factory=dict,
        description="Updated configuration values for the application.",
    )
    custom_compose_config: FullAdmin[Secret[dict]] = Field(
        default_factory=dict,
        description="Updated Docker Compose configuration as a structured object.",
    )
    custom_compose_config_string: FullAdmin[Secret[Multiline[LongString]]] = Field(
        default="",
        description="Updated Docker Compose configuration as a YAML string.",
    )


@model
class AppUpdateArgs:
    app_name: NonEmptyString = Field(description="Name of the application to update.")
    update: AppUpdate = Field(
        default=AppUpdate(),
        description="Updated configuration and settings for the application.",
    )
    options: AppOptions = Field(default=AppOptions(), description="Options for the path the app uses.")


@model
class AppUpdateResult:
    result: AppEntry = Field(description="The updated application entry with new configuration details.")


@model
class AppPathCompatibilityChecksArgs:
    data: AppCreate | AppUpdate = Field(description="The data of the `app.create` or `app.update` call to check.")
    app_name: str | None = Field(
        default=None,
        description="Name of the installed application that `data` updates. `null` when `data` creates one.",
    )


@model
class AppPathCompatibilityChecksResult:
    result: dict[str, list[FilesystemCompatibilityPathConsumer]] = Field(
        description="Every path with the consumers that conflict with an app on it. The list is empty when none does.",
    )


@model
class AppDelete:
    remove_images: bool = Field(
        default=True,
        description="Whether to remove Docker images associated with the application.",
    )
    remove_ix_volumes: bool = Field(default=False, description="Whether to remove TrueNAS-managed storage volumes.")
    force_remove_custom_app: bool = Field(
        default=False,
        description="Force removal of custom applications that might have important data or configurations.",
    )


@model
class AppDeleteArgs:
    app_name: NonEmptyString = Field(description="Name of the application to delete.")
    options: AppDelete = Field(
        default=AppDelete(),
        description="Options controlling what gets removed along with the application.",
    )


@model
class AppDeleteResult:
    result: Literal[True] = Field(description="Returns `true` when the application is successfully deleted.")


@model
class AppConfigArgs:
    app_name: NonEmptyString = Field(description="Name of the application to retrieve configuration for.")


@model
class AppConfigResult:
    result: dict[str, Any] = Field(description="The current configuration object for the application.")


@model
class AppConvertToCustomArgs:
    app_name: NonEmptyString = Field(description="Name of the catalog application to convert to a custom application.")


@model
class AppConvertToCustomResult:
    result: AppEntry = Field(description="The application entry after conversion to a custom application.")


@model
class AppStopArgs:
    app_name: NonEmptyString = Field(description="Name of the application to stop.")


@model
class AppStopResult:
    result: None = Field(description="Returns `null` when the application is successfully stopped.")


@model
class AppStartArgs:
    app_name: NonEmptyString = Field(description="Name of the application to start.")


@model
class AppStartResult:
    result: None = Field(description="Returns `null` when the application is successfully started.")


@model
class AppRedeployArgs:
    app_name: NonEmptyString = Field(
        description="Name of the application to redeploy (stop, pull latest images, and restart).",
    )


@model
class AppRedeployResult:
    result: AppEntry = Field(description="The application entry after successful redeployment.")


@model
class AppOutdatedDockerImagesArgs:
    app_name: NonEmptyString = Field(description="Name of the application to check for outdated Docker images.")


@model
class AppOutdatedDockerImagesResult:
    result: list[NonEmptyString] = Field(description="Array of Docker image names that have updates available.")


@model
class AppPullImages:
    redeploy: bool = Field(default=True, description="Whether to redeploy the application after pulling new images.")


@model
class AppPullImagesArgs:
    app_name: NonEmptyString = Field(description="Name of the application to pull images for.")
    options: AppPullImages = Field(
        default=AppPullImages(),
        description="Options for pulling images including whether to redeploy.",
    )


@model
class AppPullImagesResult:
    result: None = Field(description="Returns `null` when the application images are successfully pulled.")


@model
class AppContainerIDOptions:
    alive_only: bool = Field(
        default=True,
        description="Whether to return only running/active containers (`true`) or include all containers (`false`).",
    )


@model
class AppContainerIdsArgs:
    app_name: NonEmptyString = Field(description="Name of the application to get container IDs for.")
    options: AppContainerIDOptions = Field(
        default=AppContainerIDOptions(),
        description="Options for filtering the returned container list.",
    )


@model
class ContainerDetails:
    id: NonEmptyString = Field(description="Unique identifier for the container.")
    service_name: NonEmptyString = Field(description="Name of the service this container provides.")
    image: NonEmptyString = Field(description="Docker image name and tag used by this container.")
    state: CONTAINER_STATES = Field(description="Current state of the container.")


type AppContainerResponse = dict[str, ContainerDetails]
"""Object mapping container IDs to their detailed information."""


@model
class AppContainerIdsResult:
    result: AppContainerResponse = Field(description="Object containing container ID to details mappings.")


@model
class AppContainerConsoleChoicesArgs:
    app_name: NonEmptyString = Field(description="Name of the application to get console choices for.")


@model
class AppContainerConsoleChoicesResult:
    result: AppContainerResponse = Field(
        description="Object containing container choices available for console access.",
    )


@model
class AppCertificateChoicesArgs:
    pass


@model
class AppCertificate:
    id: int = Field(description="Unique identifier for the certificate.")
    name: NonEmptyString = Field(description="Display name of the certificate.")


AppCertificateChoices = list[AppCertificate]


@model
class AppCertificateChoicesResult:
    result: AppCertificateChoices = Field(
        description="Array of available certificates that can be used by applications.",
    )


@model
class AppUsedPortsArgs:
    pass


@model
class AppUsedPortsResult:
    result: list[int] = Field(description="Array of port numbers currently in use by any application.")


@model
class AppUsedHostIpsArgs:
    pass


@model
class AppUsedHostIpsResult:
    result: dict[str, list[str]] = Field(
        description="Object mapping application names to arrays of host IP addresses they use.",
    )


@model
class AppIpChoicesArgs:
    pass


AppIpChoices = dict[NonEmptyString, NonEmptyString]


@model
class AppIpChoicesResult:
    result: AppIpChoices = Field(description="Object mapping IP addresses to their descriptive names.")


@model
class AppAvailableSpaceArgs:
    pass


@model
class AppAvailableSpaceResult:
    result: int = Field(description="Available disk space in bytes for application storage.")


@model
class AppGpuChoicesArgs:
    pass


@model
class GPU:
    vendor: NonEmptyString | None = Field(
        examples=["NVIDIA", "AMD", "Intel"],
        description="GPU vendor name. `null` if not detected.",
    )
    description: Multiline[LongString] | None = Field(
        description="Human-readable description of the GPU device. `null` if not available.",
    )
    error: Multiline[NonEmptyString] | None = Field(
        description="Error message if the GPU cannot be accessed or configured. `null` if no errors.",
    )
    vendor_specific_config: dict = Field(description="Configuration options specific to the GPU vendor.")
    gpu_details: dict = Field(description="Detailed information about the GPU hardware and capabilities.")
    pci_slot: NonEmptyString | None = Field(
        description="PCI slot identifier where the GPU is installed. `null` if not available.",
    )


type AppGPUResponse = dict[str, GPU]


@model
class AppGpuChoicesResult:
    result: AppGPUResponse = Field(description="Object mapping GPU identifiers to their detailed information.")


@model
class AppRollbackOptions:
    app_version: NonEmptyString = Field(description="Target version to rollback to.")
    rollback_snapshot: bool = Field(
        default=True,
        description="Whether to create a snapshot before performing the rollback.",
    )


@model
class AppRollbackArgs:
    app_name: NonEmptyString = Field(description="Name of the application to rollback.")
    options: AppRollbackOptions = Field(description="Rollback options.")


@model
class AppRollbackResult:
    result: AppEntry = Field(description="The application entry after successful rollback.")


@model
class AppRollbackVersionsArgs:
    app_name: NonEmptyString = Field(description="Name of the application to get rollback versions for.")


@model
class AppRollbackVersionsResult:
    result: list[NonEmptyString] = Field(description="Array of version strings available for rollback.")


@model
class AppUpgradeOptions:
    app_version: NonEmptyString = Field(
        default="latest",
        description="Target version to upgrade to. Use 'latest' for the newest available version.",
    )
    values: Secret[dict] = Field(
        default_factory=dict,
        description="Configuration values to apply during the upgrade.",
    )
    snapshot_hostpaths: bool = Field(
        default=False,
        description="Whether to create snapshots of host path volumes before upgrade.",
    )
    force_path_conflicts: bool = Field(
        default=True,  # FIXME: Set to False when UI part is ready
        description="Proceed even if a path the app uses has another conflicting consumer. The check runs only when "
        "the call includes `values`. An upgrade without `values` keeps the paths the app already has. Without the "
        "flag, the upgrade rejects such a path and names the conflicting consumers.",
    )


@model
class AppUpgradeArgs:
    app_name: NonEmptyString = Field(description="Name of the application to upgrade.")
    options: AppUpgradeOptions = Field(
        default=AppUpgradeOptions(),
        description="Options controlling the upgrade process including target version and snapshot behavior.",
    )


@model
class AppUpgradeResult:
    result: AppEntry = Field(description="The application entry after successful upgrade.")


@model
class AppUpgradeBulkEntry:
    app_name: NonEmptyString = Field(description="Name of the application to upgrade.")
    options: AppUpgradeOptions = Field(
        default=AppUpgradeOptions(),
        description="Upgrade options for this specific application.",
    )


@model
class AppUpgradeBulkArgs:
    apps: list[AppUpgradeBulkEntry] = Field(description="List of applications to upgrade, each with its own options.")


@model
class AppBulkUpgradeJobResult:
    app_name: NonEmptyString = Field(description="Name of the application.")
    error: Multiline[LongString] | None = Field(
        description="Error message if the upgrade failed, or `null` on success.",
    )
    result: AppEntry | None = Field(description="The application entry after upgrade, or `null` if the upgrade failed.")


@model
class AppUpgradeBulkResult:
    result: list[AppBulkUpgradeJobResult] = Field(
        description="Per-app upgrade results in the same order as the input list.",
    )


@model
class AppUpgradeSummaryOptions:
    app_version: NonEmptyString = Field(
        default="latest",
        description="Target version to generate upgrade summary for. Use 'latest' for the newest available version.",
    )


@model
class AppUpgradeSummaryArgs:
    app_name: NonEmptyString = Field(description="Name of the application to get upgrade summary for.")
    options: AppUpgradeSummaryOptions = Field(
        default=AppUpgradeSummaryOptions(),
        description="Options specifying the target version for the summary.",
    )


@model
class AppVersionInfo:
    version: str = Field(description="Version of the app.")
    human_version: str = Field(description="Human-readable version of the app.")


@model
class AppUpgradeSummary:
    latest_version: str = Field(description="Latest version available for the app.")
    latest_human_version: str = Field(description="Latest human readable version available for the app.")
    upgrade_version: str = Field(description="Version user has requested to be upgraded at.")
    upgrade_human_version: str = Field(description="Human-readable version user has requested to be upgraded at.")
    available_versions_for_upgrade: list[AppVersionInfo] = Field(description="List of available versions for upgrade.")
    changelog: Multiline[LongString] | None = Field(
        description="Changelog or release notes for the upgrade version. `null` if not available.",
    )


@model
class AppUpgradeSummaryResult:
    result: AppUpgradeSummary = Field(description="App upgrade summary.")


@model
class AppAvailableItem(CatalogAppInfo):
    catalog: NonEmptyString = Field(description="Name of the catalog this application comes from.")
    installed: bool = Field(description="Whether this application is currently installed on the system.")
    train: NonEmptyString = Field(
        examples=["stable", "enterprise"],
        description="The catalog train this application version belongs to.",
    )
    popularity_rank: int | None = Field(
        description=(
            "Popularity ranking of this application. Lower numbers indicate higher popularity. `null` if not ranked."
        ),
    )


@model
class AppLatestItem(AppAvailableItem):
    """Represents the latest version of an available application."""

    pass


@model
class AppCategoriesArgs:
    pass


@model
class AppCategoriesResult:
    result: list[NonEmptyString] = Field(description="Array of available application category names.")


@model
class AppSimilarArgs:
    app_name: NonEmptyString = Field(description="Name of the application to find similar apps for.")
    train: NonEmptyString = Field(examples=["stable", "enterprise"], description="The catalog train to search within.")


@model
class AppSimilarResult:
    result: list[AppAvailableItem] = Field(description="Array of applications similar to the requested one.")


@model
class AppContainerLogsFollowTailEventSourceArgs:
    tail_lines: int | None = Field(
        default=500,
        ge=1,
        description=(
            "Number of log lines to tail from the end of the log. If `null`, retrieve complete logs of the container."
        ),
    )
    app_name: str = Field(description="Name of the application whose container logs to follow.")
    container_id: str = Field(description="Unique identifier of the specific container to get logs from.")


@single_argument_result
@model
class AppContainerLogsFollowTailEventSourceEvent:
    data: Multiline[str] = Field(description="The log line content.")
    timestamp: str | None = Field(description="Timestamp of the log entry. `null` if not available.")


@model
class AppStatsEventSourceArgs:
    interval: int = Field(default=2, ge=2, description="Interval in seconds between statistics updates.")


@model
class AppStatsEventSourceEvent:
    result: list["AppStatsEventSourceEventItem"] = Field(
        description="Array of statistics for each running application.",
    )


@model
class AppStatsEventSourceEventItem:
    app_name: str = Field(description="Name of the application these statistics are for.")
    cpu_usage: int = Field(description="Percentage of cpu used by an app.")
    memory: int = Field(description="Current memory (in bytes) used by an app.")
    networks: list["AppStatsEventSourceEventItemNetwork"] = Field(
        description="Array of network interface statistics for the application.",
    )
    blkio: "AppStatsEventSourceEventItemBlkio" = Field(description="Block I/O statistics for the application.")


@model
class AppStatsEventSourceEventItemNetwork:
    interface_name: str = Field(description="Name of the interface used by the app.")
    rx_bytes: int = Field(description="Received bytes/s by an interface.")
    tx_bytes: int = Field(description="Transmitted bytes/s by an interface.")


@model
class AppStatsEventSourceEventItemBlkio:
    read: int = Field(description="Blkio read bytes.")
    write: int = Field(description="Blkio write bytes.")
