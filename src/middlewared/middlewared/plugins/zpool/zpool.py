from __future__ import annotations

import builtins
from typing import TYPE_CHECKING, Any, Iterable

from middlewared.api import Event, api_method
from middlewared.api.current import (
    ZpoolCreate,
    ZpoolCreateArgs,
    ZpoolCreateResult,
    ZpoolEntry,
    ZpoolListAddedEvent,
    ZpoolListArgs,
    ZpoolListChangedEvent,
    ZpoolListOptions,
    ZpoolListRemovedEvent,
    ZpoolListResult,
)
from middlewared.service import Service, job, private
from middlewared.service.decorators import pass_thread_local_storage

from . import zpool_create as _create
from . import zpool_list as _list
from .create_impl import ConvertedVdev, DiskToFormat, create_impl, destroy_impl, validate_impl
from .get_zpool_disks_impl import get_zpool_disks_impl
from .get_zpool_features_impl import get_zpool_features_impl
from .is_upgraded_impl import is_upgraded_impl
from .list_impl import scan_impl
from .scrub import ZpoolScrubService
from .status_impl import status_impl
from .upgrade_zpool_impl import upgrade_zpool_impl

if TYPE_CHECKING:
    from middlewared.job import Job
    from middlewared.main import Middleware
    from middlewared.utils.types import EventType

__all__ = ("ZpoolService",)


class ZpoolService(Service):
    class Config:
        namespace = "zpool"
        cli_private = True
        entry = ZpoolEntry
        events = [
            Event(
                name="zpool.list",
                description="Sent on zpool changes.",
                roles=["POOL_READ"],
                models={
                    "ADDED": ZpoolListAddedEvent,
                    "CHANGED": ZpoolListChangedEvent,
                    "REMOVED": ZpoolListRemovedEvent,
                },
            )
        ]

    def __init__(self, middleware: Middleware):
        super().__init__(middleware)
        self.scrub = ZpoolScrubService(middleware)

    @private
    @pass_thread_local_storage
    def list_impl(self, tls: Any, data: ZpoolListOptions) -> builtins.list[dict[str, Any]]:
        return _list.list_impl(tls, data)

    @private
    @pass_thread_local_storage
    def scan_impl(self, tls: Any, pool_name: str) -> dict[str, Any] | None:
        return scan_impl(tls.lzh, pool_name)

    @api_method(ZpoolListArgs, ZpoolListResult, roles=["POOL_READ"], check_annotations=True)
    def list(self, data: ZpoolListOptions) -> builtins.list[ZpoolEntry]:
        """
        List ZFS pools with flexible options for properties, topology, scan, and features.

        Returns information about both imported and non-imported pools. By default,
        only minimal data is returned (name, guid, status, health); additional
        sections like topology, scan, properties, etc. must be opted into via
        their respective flags. Pools that exist in the database but are not
        currently imported are returned with an OFFLINE status.

        The boot pool can be queried by explicitly passing its name in ``pool_names``.
        It is excluded from results when ``pool_names`` is null (list-all mode).

        Examples:

        List all pools (minimal info: name, guid, status, health):

        .. code:: json

            {}

        List specific pools with properties:

        .. code:: json

            {"pool_names": ["tank", "boot-pool"], "properties": ["size", "capacity"]}

        List with full topology and scan information:

        .. code:: json

            {"pool_names": ["tank"], "topology": true, "scan": true}

        List everything:

        .. code:: json

            {
                "topology": true,
                "scan": true,
                "expand": true,
                "features": true,
                "properties": ["size", "capacity", "health"]
            }
        """
        return _list.list_pools(self.context, data)

    @private
    def send_change_event(
        self, pool_name: str, event_type: EventType = "CHANGED", properties: Iterable[str] = ()
    ) -> ZpoolEntry | None:
        return _list.send_change_event(self.context, pool_name, event_type, properties)

    @private
    def send_removed_event(self, pool_id: int) -> None:
        """Emit a ``zpool.list`` REMOVED event for the given database id."""
        self.middleware.send_event("zpool.list", "REMOVED", id=pool_id)

    @private
    @pass_thread_local_storage
    def validate_impl(
        self,
        tls: Any,
        name: str,
        vdevs: builtins.list[ConvertedVdev],
        properties: dict[str, str],
        filesystem_properties: dict[str, str],
        force: bool,
    ) -> None:
        validate_impl(tls.lzh, name, vdevs, properties, filesystem_properties, force)

    @private
    @pass_thread_local_storage
    def destroy_impl(self, tls: Any, name: str, force: bool = False) -> None:
        destroy_impl(tls.lzh, name, force)

    @private
    @pass_thread_local_storage
    def create_impl(
        self,
        tls: Any,
        name: str,
        vdevs: builtins.list[ConvertedVdev],
        properties: dict[str, str],
        filesystem_properties: dict[str, str],
        force: bool,
    ) -> None:
        create_impl(tls.lzh, name, vdevs, properties, filesystem_properties, force)

    @api_method(
        ZpoolCreateArgs,
        ZpoolCreateResult,
        roles=["POOL_WRITE"],
        audit="Pool create",
        audit_extended=lambda data: data["name"],
        check_annotations=True,
    )
    @job(lock="pool_createupdate")
    def create(self, job: Job, data: ZpoolCreate) -> ZpoolEntry:
        """
        Create a ZFS pool, as ``zpool create`` does.

        ``topology`` is the vdev grammar of ``zpool create`` keyed the way :method:`zpool.list` reports it,
        ``properties`` are ``-o`` pool properties and ``filesystem_properties`` are ``-O`` root filesystem
        properties, all given by native name; root filesystem properties take the value types
        :method:`zfs.resource.create` accepts. Fields left null take the TrueNAS defaults. The pool is created
        through ``truenas_pylibzfs`` and returned as :method:`zpool.list` reports it, so the entry reflects
        the values as canonicalized by ZFS, not the input.

        Every disk referenced by the topology is formatted first, so a disk that is currently in use fails
        validation before any disk is touched. On an HA system this must run on the active controller.

        Encrypted pool roots are not created here; use :method:`zfs.resource.create` to add encrypted datasets
        to the pool afterwards.

        .. versionadded:: 28.0.0

        Create a pool named "tank": RAIDZ1 with three disks, one cache disk, one log disk, and one hot spare,
        with periodic TRIM enabled and deduplication on its root filesystem:

        .. code:: json

            {
                "name": "tank",
                "topology": {
                    "data": [{"type": "raidz1", "disks": ["sda", "sdb", "sdc"]}],
                    "log": [{"type": "disk", "disks": ["sdd"]}],
                    "cache": ["sde"],
                    "spares": ["sdf"]
                },
                "properties": {"autotrim": "on"},
                "filesystem_properties": {"dedup": "on"}
            }
        """
        return _create.create(self.context, job, data)

    @private
    def prepare_disks(
        self,
        job: Job,
        disks: dict[str, DiskToFormat],
        log_disks: builtins.list[str],
        all_sed: bool,
        schema: str,
        base_percentage: int = 0,
        upper_percentage: int = 30,
    ) -> None:
        """SED provisioning, fencing on HA, log overprovisioning and formatting, in that order."""
        _create.prepare_disks(self.context, job, disks, log_disks, all_sed, schema, base_percentage, upper_percentage)

    @private
    def format_disks(
        self,
        job: Job,
        disks: dict[str, DiskToFormat],
        base_percentage: int = 0,
        upper_percentage: int = 100,
    ) -> None:
        """Unlock and format every disk, appending each one's ZFS partition path to its vdev."""
        _create.format_disks(self.context, job, disks, base_percentage, upper_percentage)

    @private
    def register(self, name: str, all_sed: bool) -> int:
        """Mount a freshly created pool and add its database rows; returns the pool id."""
        return _create.register(self.context, name, all_sed)

    @private
    def rollback_create(self, name: str, destroy: bool, pool_id: int | None) -> None:
        _create.rollback(self.context, name, destroy, pool_id)

    @private
    def finish_create(self, name: str, pool_id: int) -> dict[str, Any]:
        """Post-creation hooks and events; returns the ``pool.query`` entry."""
        return _create.finish(self.context, name, pool_id)[0]

    @private
    def status(self, name: str | None = None, real_paths: bool = False) -> dict[str, Any]:
        """The equivalent of running 'zpool status' from the cli.

        Args:
            name: restrict the output to this pool; every imported pool otherwise.
            real_paths: resolve the underlying devices to their real device
                (i.e. /dev/disk/by-id/blah -> /dev/sda1).

        An example of what this returns looks like the following:
            {
              "disks": {
                "/dev/disk/by-partuuid/d9cfa346-8623-402f-9bfe-a8256de902ec": {
                  "pool_name": "evo",
                  "disk_status": "ONLINE",
                  "disk_read_errors": 0,
                  "disk_write_errors": 0,
                  "disk_checksum_errors": 0,
                  "vdev_name": "stripe",
                  "vdev_type": "data",
                  "vdev_disks": [
                    "/dev/disk/by-partuuid/d9cfa346-8623-402f-9bfe-a8256de902ec"
                  ]
                }
              },
              "pools": {
                "evo": {
                    "spares": {},
                    "logs": {},
                    "dedup": {},
                    "special": {},
                    "l2cache": {},
                    "data": {
                        "/dev/disk/by-partuuid/d9cfa346-8623-402f-9bfe-a8256de902ec": {
                            "pool_name": "evo",
                            "disk_status": "ONLINE",
                            "disk_read_errors": 0,
                            "disk_write_errors": 0,
                            "disk_checksum_errors": 0,
                            "vdev_name": "stripe",
                            "vdev_type": "data",
                            "vdev_disks": [
                            "/dev/disk/by-partuuid/d9cfa346-8623-402f-9bfe-a8256de902ec"
                            ]
                        }
                    }
                }
            }
        """
        return status_impl(name, real_paths)

    @private
    @pass_thread_local_storage
    def get_disks(self, tls: Any, pool_name: str) -> builtins.list[str]:
        """Whole-disk device names (e.g. sda, nvme0n1) backing every vdev of an imported pool."""
        return get_zpool_disks_impl(tls.lzh, pool_name)

    @private
    @pass_thread_local_storage
    def is_upgraded(self, tls: Any, pool_name: str) -> bool:
        """Whether every ZFS feature flag on an imported pool is ENABLED or ACTIVE."""
        return is_upgraded_impl(get_zpool_features_impl(tls.lzh, pool_name))

    @private
    @pass_thread_local_storage
    def upgrade(self, tls: Any, pool_name: str) -> None:
        """Enable every supported ZFS feature flag on an imported pool."""
        upgrade_zpool_impl(tls.lzh, pool_name)
