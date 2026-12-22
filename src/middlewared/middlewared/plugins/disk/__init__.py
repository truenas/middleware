from __future__ import annotations

from collections.abc import Iterator
from typing import TYPE_CHECKING, Any, Literal, overload

from truenas_pydisk.info import Temperature

from middlewared.api import Event, api_method
from middlewared.api.base import BaseModel
from middlewared.api.current import (
    Alert,
    DeviceDisk,
    DiskDetails,
    DiskDetailsArgs,
    DiskDetailsEntry,
    DiskDetailsResult,
    DiskDetailsUsedUnused,
    DiskEntry,
    DiskGetUsedArgs,
    DiskGetUsedResult,
    DiskPartitionEntry,
    DiskQueryAddedEvent,
    DiskQueryChangedEvent,
    DiskQueryRemovedEvent,
    DiskResetSedArgs,
    DiskResetSedResult,
    DiskSetupSedArgs,
    DiskSetupSedResult,
    DiskTemperatureAggArgs,
    DiskTemperatureAggEntry,
    DiskTemperatureAggResult,
    DiskTemperatureAlertsArgs,
    DiskTemperatureAlertsResult,
    DiskTemperaturesArgs,
    DiskTemperaturesResult,
    DiskUnlockSedArgs,
    DiskUnlockSedResult,
    DiskUpdate,
    DiskUpdateArgs,
    DiskUpdateResult,
    DiskWipeArgs,
    DiskWipeResult,
    QueryArgs,
    QueryFilters,
    QueryOptions,
    QueryOptionsCount,
    QueryOptionsGet,
)
from middlewared.service import GenericCRUDService, ValidationErrors, filterable_api_method, job, private
from middlewared.utils.disks_ import disk_class

from . import availability as _availability
from . import events as _events
from . import format as _format
from . import partitions as _partitions
from . import power_management as _power_management
from . import resize as _resize
from . import retaste as _retaste
from . import sed as _sed
from . import smart as _smart
from . import sync as _sync
from . import temperature as _temperature
from . import wipe as _wipe
from . import zfs_guid as _zfs_guid
from .crud import DiskServicePart
from .partitions import (
    DiskGetPartitionArgs,
    DiskGetPartitionResult,
    DiskGetPartitionWithUuidsArgs,
    DiskGetPartitionWithUuidsResult,
    DiskListAllPartitionsQueryResult,
    DiskListPartitionsArgs,
    DiskListPartitionsResult,
)
from .resize import DiskResizeArgs, DiskResizeDisk, DiskResizeResult
from .sed import (
    DiskMapDisksToPasswdArgs,
    DiskMapDisksToPasswdResult,
    DiskSedCredential,
    DiskSedSetupDisk,
    DiskSetupSedDiskArgs,
    DiskSetupSedDiskResult,
)
from .sync import DiskSyncAllArgs, DiskSyncAllOptions, DiskSyncAllResult
from .zfs_guid import DiskDiskByZfsGuidArgs, DiskDiskByZfsGuidResult

if TYPE_CHECKING:
    from middlewared.job import Job
    from middlewared.main import Middleware

__all__ = ("DiskService",)


class DiskCopySettingsArgs(BaseModel):
    old: DiskEntry
    new_identifier: str
    copy_settings: bool
    copy_description: bool


class DiskCopySettingsResult(BaseModel):
    result: None


class DiskPowerManagementArgs(BaseModel):
    dev: str
    disk: DiskEntry | None = None


class DiskPowerManagementResult(BaseModel):
    result: None


class DiskService(GenericCRUDService[DiskEntry, str]):
    _svc_part: DiskServicePart

    class Config:
        datastore_primary_key = "identifier"
        datastore_primary_key_type = "string"
        event_register = False
        event_send = False
        cli_namespace = "storage.disk"
        role_prefix = "DISK"
        entry = DiskEntry
        generic = True
        events = [
            Event(
                name="disk.query",
                description="Sent on disk changes.",
                roles=["READONLY_ADMIN"],
                models={
                    "ADDED": DiskQueryAddedEvent,
                    "CHANGED": DiskQueryChangedEvent,
                    "REMOVED": DiskQueryRemovedEvent,
                },
            )
        ]

    def __init__(self, middleware: Middleware) -> None:
        super().__init__(middleware)
        self._svc_part = DiskServicePart(self.context)
        self._temperature_cache: dict[str, tuple[Temperature, float]] = {}
        self._expired_disks: set[str] = set()

    @overload
    async def query(self, filters: list[Any], options: QueryOptionsCount) -> int: ...  # type: ignore[overload-overlap]

    @overload
    async def query(self, filters: list[Any], options: QueryOptionsGet) -> DiskEntry: ...  # type: ignore[overload-overlap]

    @overload
    async def query(self, filters: list[Any] | None = None, options: QueryOptions | None = None) -> list[DiskEntry]: ...

    @filterable_api_method(item=DiskEntry, check_annotations=True)
    async def query(
        self, filters: QueryFilters | None = None, options: QueryOptions | None = None
    ) -> list[DiskEntry] | DiskEntry | int:
        """
        Query disks.

        The following ``query-options.extra`` options are supported:

        ``include_expired`` *(bool)*:
            Also include expired disks (``false`` by default).

        ``passwords`` *(bool)*:
            Don't hide the KMIP password for the disks (``false`` by default).

        ``pools`` *(bool)*:
            Join the pool name for each disk (``false`` by default).
        """
        return await self._svc_part.query(filters or [], options or QueryOptions())

    @api_method(DiskUpdateArgs, DiskUpdateResult, check_annotations=True)
    async def do_update(self, id_: str, data: DiskUpdate) -> DiskEntry:
        """
        Update disk of ``id``.
        """
        return await self._svc_part.do_update(id_, data)

    @api_method(DiskCopySettingsArgs, DiskCopySettingsResult, private=True, check_annotations=True)
    async def copy_settings(
        self,
        old: DiskEntry,
        new_identifier: str,
        copy_settings: bool,
        copy_description: bool,
    ) -> None:
        await self._svc_part.copy_settings(old, new_identifier, copy_settings, copy_description)

    @private
    async def check_clean(self, disk: str) -> bool:
        return not await self.call2(self.list_partitions, disk)

    @private
    def configure_power_management(self) -> None:
        """
        This runs on boot to properly configure all power management options
        (Advanced Power Management and IDLE) for all disks.
        """
        _power_management.configure_power_management(self.context)

    @api_method(DiskPowerManagementArgs, DiskPowerManagementResult, private=True, check_annotations=True)
    async def power_management(self, dev: str, disk: DiskEntry | None = None) -> None:
        """
        Sets power management for `dev`.
        `disk` is the disk.query entry and optional so this can be called only with disk name.
        """
        await _power_management.power_management(self.context, dev, disk)

    @private
    async def get_unused(self, join_partitions: bool = False) -> list[DiskDetailsEntry]:
        """
        Return disks that are NOT in use by any zpool that is currently imported OR exported.

        `join_partitions`: Bool, when True will return all partitions currently written to disk
            NOTE: this is an expensive operation
        """
        return (await _availability.details_impl(self.context, join_partitions)).unused

    @api_method(DiskGetUsedArgs, DiskGetUsedResult, roles=["REPORTING_READ"], check_annotations=True)
    async def get_used(self, join_partitions: bool) -> list[DiskDetailsEntry]:
        """
        Return disks that are in use by any zpool that is currently imported. It will
        also return disks that are in use by any zpool that is exported.

        .. note::

            Enabling ``join_partitions`` is an expensive operation.
        """
        return (await _availability.details_impl(self.context, join_partitions)).used

    @api_method(DiskDetailsArgs, DiskDetailsResult, roles=["REPORTING_READ"], check_annotations=True)
    async def details(self, data: DiskDetails) -> list[DiskDetailsEntry] | DiskDetailsUsedUnused:
        """Return detailed information for all disks on the system."""
        return await _availability.details(self.context, data)

    @private
    async def get_reserved(self) -> list[str]:
        return await _availability.get_reserved(self.context)

    @private
    async def check_disks_availability(self, disks: list[str], allow_duplicate_serials: bool) -> ValidationErrors:
        """
        Makes sure the disks are present in the system and not reserved
        by anything else (boot, pool, iscsi, etc).
        """
        return await _availability.check_disks_availability(self.context, disks, allow_duplicate_serials)

    @private
    def get_disks(self, name_filters: list[str] | None = None) -> Iterator[disk_class.DiskEntry]:
        return _partitions.get_disks(name_filters)

    @private
    def get_dev_size(self, device: str) -> int | None:
        return _partitions.get_dev_size(device)

    @api_method(DiskListPartitionsArgs, DiskListPartitionsResult, private=True, check_annotations=True)
    def list_partitions(self, disk: str) -> list[DiskPartitionEntry]:
        return _partitions.list_partitions(disk)

    @api_method(QueryArgs, DiskListAllPartitionsQueryResult, private=True, check_annotations=True)
    async def list_all_partitions(
        self,
        filters: QueryFilters,
        options: QueryOptions = QueryOptions(),
    ) -> list[DiskPartitionEntry] | DiskPartitionEntry | int:
        """
        Returns list of all partitions present in the system
        """
        return await _partitions.list_all_partitions(self.context, filters, options)

    @api_method(DiskGetPartitionArgs, DiskGetPartitionResult, private=True, check_annotations=True)
    async def get_partition(self, disk: str) -> DiskPartitionEntry | None:
        """Returns the ZFS partition of `disk`, if any."""
        return await _partitions.get_partition_with_uuids(self.context, disk, [await self.get_zfs_part_type()])

    @api_method(
        DiskGetPartitionWithUuidsArgs,
        DiskGetPartitionWithUuidsResult,
        private=True,
        check_annotations=True,
    )
    async def get_partition_with_uuids(self, disk: str, uuids: list[str]) -> DiskPartitionEntry | None:
        return await _partitions.get_partition_with_uuids(self.context, disk, uuids)

    @private
    def get_part_uuid_from_udev(self, disk: str, part_type: str) -> str | None:
        return _partitions.get_part_uuid_from_udev(disk, part_type)

    @private
    def gptid_from_part_type(self, disk: str, part_type: str, retries: int = 10, sleep_time: float = 0.5) -> str:
        return _partitions.gptid_from_part_type(disk, part_type, retries, sleep_time)

    @private
    async def get_zfs_part_type(self) -> str:
        return "6a898cc3-1dd2-11b2-99a6-080020736631"

    @private
    def label_to_dev(self, label: str) -> str | None:
        return _partitions.label_to_dev(label)

    @private
    def label_to_disk(self, label: str) -> str | None:
        return _partitions.label_to_disk(label)

    @private
    def get_disk_from_partition(self, part_name: str) -> str | None:
        return _partitions.get_disk_from_partition(part_name)

    @private
    def get_partition_for_disk(self, disk: str, partition: int | str) -> str:
        return _partitions.get_partition_for_disk(disk, partition)

    @private
    def get_data_partition_size(self, disk: str, partition_start: int = 0) -> int:
        return _format.get_data_partition_size(disk, partition_start)

    @private
    def format(self, disk: str, size: int | None = None) -> None:
        """Format a data drive"""
        _format.format_disk(self.context, disk, size)

    @api_method(DiskResizeArgs, DiskResizeResult, private=True, check_annotations=True)
    @job(lock="disk_resize")
    async def resize(
        self,
        job: Job,
        data: list[DiskResizeDisk],
        sync: bool = True,
        raise_error: bool = False,
    ) -> None:
        """
        Resize the given disks. A disk with a `size` is overprovisioned to that size. A disk without a `size` is
        restored to its original size.
        """
        await _resize.resize(self.context, job, data, sync, raise_error)

    @private
    @job(lock="disk_retaste", lock_queue_size=1)
    def retaste(self, job: Job, disks_serials: list[str] | None = None) -> str:
        return _retaste.retaste(self.context, job, disks_serials)

    @api_method(DiskSetupSedDiskArgs, DiskSetupSedDiskResult, private=True, check_annotations=True)
    async def setup_sed_disk(self, disk: DiskSedSetupDisk) -> tuple[bool, str, str | None]:
        """
        Unlock or initialize a SED disk for a pool.
        Returns `(success, disk_name, error)`.
        """
        return await _sed.setup_sed_disk(disk)

    @private
    async def setup_sed_disks_for_pool(
        self,
        disks: list[str],
        schema_name: str,
        validate_all_disks_are_sed: bool = False,
    ) -> None:
        await _sed.setup_sed_disks_for_pool(self.context, disks, schema_name, validate_all_disks_are_sed)

    @api_method(DiskResetSedArgs, DiskResetSedResult, roles=["DISK_WRITE"], check_annotations=True)
    async def reset_sed(self, options: DiskResetSedArgs) -> Literal[True]:
        """
        Reset SED disk.
        """
        return await _sed.reset_sed(self.context, options)

    @api_method(DiskSetupSedArgs, DiskSetupSedResult, roles=["DISK_WRITE"], check_annotations=True)
    async def setup_sed(self, options: DiskSetupSedArgs) -> Literal[True]:
        """
        Setup specified ``options.name`` SED disk.
        """
        return await _sed.setup_sed(self.context, options)

    @api_method(DiskUnlockSedArgs, DiskUnlockSedResult, roles=["DISK_WRITE"], check_annotations=True)
    async def unlock_sed(self, options: DiskUnlockSedArgs) -> Literal[True]:
        """
        Unlock specified ``options.name`` SED disk.
        """
        return await _sed.unlock_sed(self.context, options)

    @private
    async def should_try_unlock(self, force: bool = False) -> bool:
        return await _sed.should_try_unlock(self.context, force)

    @api_method(DiskMapDisksToPasswdArgs, DiskMapDisksToPasswdResult, private=True, check_annotations=True)
    async def map_disks_to_passwd(self, disk_name: str | None = None) -> list[DiskSedCredential]:
        return await _sed.map_disks_to_passwd(self.context, disk_name)

    @private
    async def sed_unlock_all(self, force: bool = False) -> bool | None:
        return await _sed.sed_unlock_all(self.context, force)

    @private
    async def sed_unlock_impl(self, disk_name: str, force: bool = False) -> bool | None:
        return await _sed.sed_unlock_impl(self.context, disk_name, force)

    @private
    def is_sed(self, disk_name: str) -> bool | None:
        return _sed.is_sed(disk_name)

    @private
    async def sed_initial_setup(self, disk_name: str, password: str) -> str | None:
        return await _sed.sed_initial_setup(self.context, disk_name, password)

    @private
    def smart_test(self, type_: Literal["LONG", "SHORT", "OFFLINE", "CONVEYANCE"], disks: list[str]) -> None:
        _smart.smart_test(self.context, type_, disks)

    @private
    def device_to_identifier(self, name: str, disks: dict[str, DeviceDisk]) -> str:
        return _sync.device_to_identifier(name, disks)

    @private
    async def sync(self, name: str) -> None:
        """
        Syncs a disk `name` with the database cache.
        """
        await _sync.sync(self.context, name)

    @api_method(DiskSyncAllArgs, DiskSyncAllResult, private=True, check_annotations=True)
    @job(lock="disk.sync_all")
    def sync_all(self, job: Job, opts: DiskSyncAllOptions = DiskSyncAllOptions()) -> str | None:
        """Synchronize all disks with the cache in database."""
        return _sync.sync_all(self.context, job, opts)

    @private
    def sync_size_if_changed(self, name: str) -> None:
        _sync.sync_size_if_changed(self.context, name)

    @private
    async def restart_services_after_sync(self) -> None:
        await self._svc_part._service_change("snmp", "restart")

    @private
    async def init_datastore_events_processor(self) -> None:
        self._expired_disks = await _sync.init_datastore_events_processor(self.context)

    @private
    async def process_datastore_event(
        self,
        type_: str,
        kwargs: dict[str, Any],
    ) -> tuple[str, dict[str, Any]] | None:
        return _sync.process_datastore_event(self._expired_disks, type_, kwargs)

    @api_method(DiskTemperaturesArgs, DiskTemperaturesResult, roles=["REPORTING_READ"], check_annotations=True)
    def temperatures(self, names: list[str], include_thresholds: bool) -> dict[str, Any]:
        """
        Returns disk temperatures for disks in degrees celsius.

        .. note::

            Disk temperatures are not retrieved more than once every 5 minutes.
        """
        return _temperature.temperatures(self.context, self._temperature_cache, names, include_thresholds)

    @api_method(DiskTemperatureAggArgs, DiskTemperatureAggResult, roles=["REPORTING_READ"], check_annotations=True)
    def temperature_agg(self, names: list[str], days: int) -> dict[str, DiskTemperatureAggEntry]:
        """Returns min/max/avg temperature for ``names`` disks over the last ``days`` days."""
        return _temperature.temperature_agg(self.context, names, days)

    @api_method(
        DiskTemperatureAlertsArgs,
        DiskTemperatureAlertsResult,
        roles=["REPORTING_READ"],
        check_annotations=True,
    )
    async def temperature_alerts(self, names: list[str]) -> list[Alert]:
        """Returns existing temperature alerts for specified disks."""
        return await _temperature.temperature_alerts(self.context, names)

    @private
    def get_partitions_quick(self, dev_name: str, tries: int | None = None) -> dict[int, int]:
        return _wipe.get_partitions_quick(self.context, dev_name, tries)

    @api_method(DiskWipeArgs, DiskWipeResult, audit="Disk Wipe", roles=["DISK_WRITE"], check_annotations=True)
    @job(
        lock=lambda args: args[0],
        description=lambda dev, mode, *args: f"{mode.replace('_', ' ').title()} wipe of disk {dev}",
        abortable=True,
    )
    async def wipe(self, job: Job, dev: str, mode: Literal["QUICK", "FULL", "FULL_RANDOM"], sync: bool = True) -> None:
        """Performs a wipe of a disk ``dev``."""
        await _wipe.wipe(self.context, job, dev, mode, sync)

    @api_method(DiskDiskByZfsGuidArgs, DiskDiskByZfsGuidResult, private=True, check_annotations=True)
    async def disk_by_zfs_guid(self, guid: str) -> DiskEntry | None:
        return await _zfs_guid.disk_by_zfs_guid(self.context, guid)

    @private
    async def sync_all_zfs_guid(self) -> None:
        await _zfs_guid.sync_all_zfs_guid(self.context)

    @private
    async def sync_zfs_guid(self, pool_id_or_pool: dict[str, Any] | str | int) -> None:
        await _zfs_guid.sync_zfs_guid(self.context, pool_id_or_pool)


async def _event_system_ready(middleware: Middleware, event_type: str, args: Any) -> None:
    middleware.create_task(middleware.call2(middleware.services.disk.configure_power_management))


async def setup(middleware: Middleware) -> None:
    # Run disk tasks once system is ready (e.g. power management)
    middleware.event_subscribe("system.ready", _event_system_ready)
    middleware.register_hook("udev.block", _events.udev_block_devices_hook)
    middleware.register_hook("zfs.pool.events", _zfs_guid.zfs_events_hook)
    middleware.register_hook("pool.post_create_or_update", _zfs_guid.pool_post_create_or_update_hook)

    await middleware.call2(middleware.services.disk.init_datastore_events_processor)
    await middleware.call(
        "datastore.register_event",
        {
            "datastore": "storage.disk",
            "plugin": "disk",
            "prefix": "disk_",
            "extra": {"include_expired": True},
            "id": "identifier",
            "process_event": "disk.process_datastore_event",
        },
    )
