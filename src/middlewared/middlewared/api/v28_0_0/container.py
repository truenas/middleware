from typing import Annotated, Literal, Union

from middlewared.api.base import (
    Field,
    LibvirtUUID,
    Multiline,
    NonEmptyString,
    OneOf,
    PositiveInt,
    model,
)
from middlewared.utils.lang import undefined

from .container_device import ContainerDeviceEntry

__all__ = [
    "ContainerEntry",
    "ContainerStatus",
    "ContainerCreateArgs",
    "ContainerCreateResult",
    "ContainerCreate",
    "ContainerUpdateArgs",
    "ContainerUpdateResult",
    "ContainerUpdate",
    "ContainerDeleteArgs",
    "ContainerDeleteResult",
    "ContainerDeleteOptions",
    "ContainerPoolChoicesArgs",
    "ContainerPoolChoicesResult",
    "ContainerStartArgs",
    "ContainerStartResult",
    "ContainerStopArgs",
    "ContainerStopResult",
    "ContainerStopOptions",
    "ContainerMigrateArgs",
    "ContainerMigrateResult",
    "ContainersMetricsEventSourceArgs",
    "ContainersMetricsEventSourceEvent",
]


@model
class DefaultIdmapConfiguration:
    type: Literal["DEFAULT"] = Field(description="Configuration type for default ID mapping.")


@model
class IsolatedIdmapConfiguration:
    type: Literal["ISOLATED"] = Field(description="Configuration type for isolated ID mapping.")
    slice: PositiveInt | None = Field(
        lt=1000,
        description="`null` when creating means we'll look up an unused slice on backend.",
    )


IdmapConfiguration = Annotated[
    Union[
        DefaultIdmapConfiguration,
        IsolatedIdmapConfiguration,
    ],
    OneOf("type"),
]


@model
class ContainerStatus:
    state: Literal["RUNNING", "STOPPED", "SUSPENDED"] = Field(description="Container state.")
    pid: int | None = Field(
        description=(
            "Container host PID (if running). Informational only do not rely on this value to identify the container's "
            "init process."
        ),
    )
    domain_state: NonEmptyString | None = Field(description="Domain state reported by libvirt.")


@model
class ContainerEntry:
    id: int = Field(description="Container ID.")
    uuid: str = Field(
        description=(
            "Container UUID (for libvirt). Assigned when the container is created and cannot be changed afterwards."
        ),
    )
    name: NonEmptyString = Field(description="Container name.")
    description: Multiline[str] = Field(default="", description="Container description.")
    devices: list[ContainerDeviceEntry] = Field(default=[], description="Container's devices.")
    cpuset: str | None = Field(
        default=None,
        description="List of physical CPU numbers that domain process and virtual CPUs can be pinned to by default.",
    )
    memory: int | None = Field(
        default=None,
        ge=20,
        description=(
            "Hard memory limit for the container in mebibytes (MiB), also reported as its total memory. "
            "`null` means no limit: the container sees the host's physical memory. "
            "Changes take effect the next time the container starts."
        ),
    )
    autostart: bool = Field(default=True, description="Automatically start the container on boot.")
    time: Literal["LOCAL", "UTC"] = Field(
        default="LOCAL",
        description="Whether container time should be local time or UTC time.",
    )
    shutdown_timeout: int = Field(
        ge=5,
        le=300,
        default=90,
        description="How many seconds to wait for container to shut down before killing it.",
    )
    dataset: str = Field(description="Which dataset to use as the container root filesystem.")
    init: str = Field(default="/sbin/init", description='"init" process commandline.')
    initdir: str | None = Field(default=None, description='"init" process working dir.')
    initenv: dict[str, Multiline[str]] = Field(default={}, description='"init" process environment variables.')
    inituser: str | None = Field(default=None, description='"init" process username.')
    initgroup: str | None = Field(default=None, description='"init" process group.')
    idmap: IdmapConfiguration | None = Field(
        default=DefaultIdmapConfiguration(type="DEFAULT"),
        description=(
            "Idmap configuration for the container There are three two possible values: DEFAULT: This applies the "
            "standard TrueNAS idmap namespace configuration. It changes user ID (UID) 0 (root) in the container to UID "
            "2147000001 (truenas_container_unpriv_root). It offsets the other container UIDs by the same amount. For "
            "example, UID 1000 in the container becomes UID 2147001001 in the host. ISOLATED: Same as `DEFAULT`, but "
            "UID will be calculated as `2147000001 + 65536 * slice`. This will ensure unique ID for each container "
            "(provided that the `slice` is also unique). None: The container does not apply any idmap namespace. "
            "Container UIDs map directly to host UIDs. For example, UID 0 in the container is UID 0 in the host. "
            "WARNING: For security, use the DEFAULT value. Security best practice is to run containers with idmap "
            "namespaces."
        ),
    )
    capabilities_policy: Literal["DEFAULT", "ALLOW", "DENY"] = Field(
        default="DEFAULT",
        description=(
            "Default rules for capabilities: either keep the default behavior that is dropping the following "
            "capabilities: sys_module, sys_time, mknod, audit_control, mac_admin. Or keep all capabilities, or drop all"
            " capabilities."
        ),
    )
    capabilities_state: dict[str, bool] = Field(default={}, description="Enable or disable specific capabilities.")
    status_or_null: ContainerStatus | None = Field(
        api_name="status",
        description="Container state. `null` if `query-options.extra.retrieve_status` is `false`.",
    )

    @property
    def status(self) -> ContainerStatus:
        # Query result items leave unselected fields `undefined`.
        if self.status_or_null is None or self.status_or_null is undefined:
            raise ValueError(
                "Status was not retrieved; the query set `retrieve_status` to false or did not select `status`"
            )
        return self.status_or_null


@model(omit=("id", "dataset", "status_or_null", "devices"))
class ContainerCreate(ContainerEntry):
    uuid: LibvirtUUID | None = Field(
        default=None,
        description=(
            "Container UUID (for libvirt). Auto-generated if not provided. It cannot be changed after creation. "
            "Normalized to lowercase hyphenated form."
        ),
    )
    pool: str | None = Field(
        default=None,
        description="Pool to use for this container. Leave it null to use container preferred pool instead.",
    )
    image: "ContainerCreateImage" = Field(description="Image to use for container creation.")


@model
class ContainerCreateImage:
    name: str = Field(description="Image name. Use `container.image.query_registry` to list all available images.")
    version: str = Field(
        description="Image version. Use `container.image.query_registry` to list all available images.",
    )


@model
class ContainerCreateArgs:
    container_create: ContainerCreate = Field(description="Container creation parameters.")


@model
class ContainerCreateResult:
    result: ContainerEntry = Field(description="Newly created container.")


@model(update=True, omit=("uuid", "pool", "image", "idmap"))
class ContainerUpdate(ContainerCreate):
    pass


@model
class ContainerUpdateArgs:
    id: int = Field(description="Container ID.")
    container_update: ContainerUpdate = Field(description="New container parameters.")


@model
class ContainerUpdateResult:
    result: ContainerEntry = Field(description="Updated container.")


@model
class ContainerDeleteOptions:
    force: bool = Field(
        default=False,
        description=("Force deletion of a container that is not stopped (running or suspended) by stopping it first."),
    )
    recursive: bool = Field(
        default=False,
        description=(
            "Destroy everything the container's dataset carries along with the container: its child datasets and "
            "snapshots, any clones of those snapshots wherever in the pool they live, and any holds held on them - "
            "releasing a hold can break a replication task that depends on it. Deleting a container whose dataset "
            "has child datasets or snapshots fails without this. None of what is destroyed can be recovered "
            "afterwards."
        ),
    )


@model
class ContainerDeleteArgs:
    id: int = Field(description="Container ID.")
    options: ContainerDeleteOptions = Field(default=ContainerDeleteOptions(), description="Container deletion options.")


@model
class ContainerDeleteResult:
    result: None


@model
class ContainerPoolChoicesArgs:
    pass


@model
class ContainerPoolChoicesResult:
    result: dict[str, str] = Field(
        description="Object of available ZFS pools that can be used for container root filesystem.",
    )


@model
class ContainerStartArgs:
    id: int = Field(description="Container ID.")


@model
class ContainerStartResult:
    result: None


@model
class ContainerStopOptions:
    force: bool = Field(default=False, description="Kill the container.")
    force_after_timeout: bool = Field(
        default=False,
        description="Kill the container if it does not stop within the `shutdown_timeout`.",
    )


@model
class ContainerStopArgs:
    id: int = Field(description="Container ID.")
    options: ContainerStopOptions = Field(default=ContainerStopOptions(), description="Container stop options.")


@model
class ContainerStopResult:
    result: None


@model
class ContainerMigrateArgs:
    pass


@model
class ContainerMigrateResult:
    result: None


@model
class ContainersMetricsEventSourceArgs:
    interval: int = Field(
        default=2,
        ge=2,
        description="Interval in seconds between metrics updates (minimum 2 seconds).",
    )


@model
class ContainersMetricsEventSourceEvent:
    result: dict[str, dict] = Field(
        examples=[
            {
                "15": {
                    "cpu": {"cpu_user_percentage": 12.5, "cpu_system_percentage": 1.25},
                    "mem_usage": {"mem_usage_ram_mib": 28.438, "mem_usage_swap_mib": 0},
                    "io": {"io_read_kib_s": 0, "io_write_kib_s": 512.0},
                    "serviced_ops": {"serviced_ops_read_operations_s": 0, "serviced_ops_write_operations_s": 4.0},
                    "pids_current": {"pids_current_pids_pids": 12},
                    "io_full_pressure": {"io_full_pressure_full_60_percentage": 0.25},
                }
            }
        ],
        description="Real-time metrics data for all virtual instances.",
    )
