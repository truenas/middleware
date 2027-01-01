from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from truenas_pylicensed.features import LicenseFeature

from middlewared.api.base import updated, validate
from middlewared.api.current import DiskEntry, DiskUpdate, QueryOptions, ZpoolListOptions
from middlewared.service import CRUDServicePart, ServiceChangeMixin, ValidationError
from middlewared.service_exception import InstanceNotFound
import middlewared.sqlalchemy as sa
from middlewared.utils.disks_ import disk_class

from .power_management import power_management


def sed_statuses(names: list[str]) -> dict[str, tuple[str, int | None]]:
    # pylibsed drops the GIL for each drive round trip, so the disks are probed in parallel.
    # An Enterprise SSC probe is several TCG sessions and takes about 0.34 s a disk.
    with ThreadPoolExecutor(max_workers=64) as executor:
        return dict(
            zip(
                names,
                executor.map(
                    lambda name: disk_class.DiskEntry(name=name, devpath=f"/dev/{name}").sed_status(),
                    names,
                ),
            )
        )


class DiskModel(sa.Model):
    __tablename__ = "storage_disk"

    disk_identifier = sa.Column(sa.String(42), primary_key=True)
    disk_name = sa.Column(sa.String(120))
    disk_subsystem = sa.Column(sa.String(10), default="")
    disk_number = sa.Column(sa.Integer(), default=1)
    disk_serial = sa.Column(sa.String(30))
    disk_lunid = sa.Column(sa.String(30), nullable=True)
    disk_size = sa.Column(sa.String(20))
    disk_description = sa.Column(sa.String(120))
    disk_transfermode = sa.Column(sa.String(120), default="Auto")
    disk_hddstandby = sa.Column(sa.String(120), default="Always On")
    disk_advpowermgmt = sa.Column(sa.String(120), default="Disabled")
    disk_expiretime = sa.Column(sa.DateTime(), nullable=True)
    disk_enclosure_slot = sa.Column(sa.Integer(), nullable=True)
    disk_passwd = sa.Column(sa.EncryptedText(), default="")
    disk_model = sa.Column(sa.String(200), nullable=True, default=None)
    disk_rotationrate = sa.Column(sa.Integer(), nullable=True, default=None)
    disk_type = sa.Column(sa.String(20), default="UNKNOWN")
    disk_kmip_uid = sa.Column(sa.String(255), nullable=True, default=None)
    disk_zfs_guid = sa.Column(sa.String(20), nullable=True)
    disk_bus = sa.Column(sa.String(20))
    disk_sed = sa.Column(sa.Boolean(), default=None, nullable=True)


class DiskServicePart(CRUDServicePart[DiskEntry, str], ServiceChangeMixin):
    _datastore = "storage.disk"
    _datastore_prefix = "disk_"
    _datastore_primary_key = "identifier"
    _datastore_sql_filters = frozenset(
        (
            "identifier",
            "name",
            "subsystem",
            "number",
            "serial",
            "lunid",
            "zfs_guid",
            "bus",
            "sed",
        )
    )
    _entry = DiskEntry

    async def _query_rows(
        self,
        filters: list[Any],
        options: QueryOptions,
        extra: dict[str, Any],
    ) -> list[dict[str, Any]]:
        datastore_filters: list[Any] = []
        if options.force_sql_filters:
            datastore_filters = list(filters)
        if not extra.get("include_expired", False):
            datastore_filters.append(["expiretime", "=", None])

        rows: list[dict[str, Any]] = await self.middleware.call(
            "datastore.query",
            self._datastore,
            datastore_filters,
            {"prefix": self._datastore_prefix},
        )
        return await self._run_extend_many(rows, await self.extend_context(rows, extra))

    async def get_instance(self, id_: str, extra: dict[str, Any] | None = None) -> DiskEntry:
        disks = await self.query([["identifier", "=", id_]], QueryOptions(extra=extra or {}))
        if not disks:
            raise InstanceNotFound(f"Disk {id_} does not exist")

        return disks[0]

    async def extend_context(self, rows: list[dict[str, Any]], extra: dict[str, Any]) -> dict[str, Any]:
        context: dict[str, Any] = {
            "passwords": extra.get("passwords", False),
            "disks_keys": {},
            "real_names": extra.get("real_names", False),
            "identifier_to_name": {},
            "pools": extra.get("pools", False),
            "boot_pool_disks": [],
            "boot_pool_name": None,
            "zfs_guid_to_pool": {},
            "sed_status": extra.get("sed_status", False),
            "sed_statuses": {},
        }

        if context["passwords"]:
            context["disks_keys"] = await self.call2(self.s.kmip.retrieve_sed_disks_keys)

        if context["real_names"]:
            context["identifier_to_name"] = {
                disk.identifier: disk.name for disk in await self.call2(self.s.disk.get_disks)
            }

        if context["pools"] or any(row["sed"] for row in rows):
            context["boot_pool_disks"] = await self.call2(self.s.boot.get_disks)

        if context["pools"]:
            context["boot_pool_name"] = await self.call2(self.s.boot.pool_name)

            for pool in await self.call2(self.s.zpool.list_impl, ZpoolListOptions(topology=True)):
                topology = await self.middleware.call("pool.transform_topology_lightweight", pool["topology"])
                for vdev in await self.middleware.call("pool.flatten_topology", topology):
                    if vdev["type"] == "DISK":
                        context["zfs_guid_to_pool"][vdev["guid"]] = pool["name"]

        if context["sed_status"]:
            boot = context["boot_pool_disks"]
            names = [
                row["name"]
                for row in rows
                if row["sed"]
                and row["name"] not in boot
                and context["identifier_to_name"].get(row["identifier"]) not in boot
            ]
            if names:
                context["sed_statuses"] = await asyncio.to_thread(sed_statuses, names)

        return context

    def extend(self, data: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        data.pop("enabled", None)
        for key in ["advpowermgmt", "hddstandby"]:
            data[key] = data[key].upper()
        try:
            data["size"] = int(data["size"])
        except ValueError:
            data["size"] = None

        data["devname"] = data["name"]
        enclosure_slot = data.pop("enclosure_slot")
        if enclosure_slot is None:
            data["enclosure"] = None
        else:
            data["enclosure"] = {"number": enclosure_slot // 1000, "slot": enclosure_slot % 1000}

        if context["passwords"]:
            if not data["passwd"]:
                data["passwd"] = context["disks_keys"].get(data["identifier"], "")
        else:
            data.pop("passwd")
            data.pop("kmip_uid")

        if data["name"] in context["boot_pool_disks"]:
            data["pool"] = context["boot_pool_name"]
        else:
            data["pool"] = context["zfs_guid_to_pool"].get(data["zfs_guid"])

        if context["real_names"]:
            data["real_name"] = context["identifier_to_name"].get(data["identifier"])

        if data["sed"] and (
            data["name"] in context["boot_pool_disks"] or data.get("real_name") in context["boot_pool_disks"]
        ):
            # A PSID reset would erase the boot device and SED setup would leave it locked at the next power cycle
            data["sed"] = False

        if context["sed_status"]:
            if data["sed"]:
                data["sed_status"], data["sed_min_password_length"] = context["sed_statuses"][data["name"]]
            else:
                data["sed_status"] = data["sed_min_password_length"] = None

        return data

    async def do_update(self, id_: str, data: DiskUpdate) -> DiskEntry:
        old = await self.get_instance(id_, {"passwords": True})
        new = updated(old, data)
        old_passwd = old.passwd
        new_passwd = new.passwd

        if new_passwd and old_passwd != new_passwd:
            entitlement = await self.call2(self.s.truenas.entitlements.check, LicenseFeature.SED)
            if not entitlement.entitled:
                raise ValidationError("disk_update.passwd", entitlement.message)

            device = disk_class.DiskEntry(name=new.name, devpath=f"/dev/{new.name}")
            if new.sed and (await asyncio.to_thread(device.sed_status))[0] == "UNINITIALIZED":
                if error := await asyncio.to_thread(device.sed_password_error, new_passwd, False):
                    raise ValidationError("disk_update.passwd", error)

        kmip_uid = old.kmip_uid
        if not new_passwd and old_passwd != new_passwd:
            if old.kmip_uid:
                self.create_task(self.call2(self.s.kmip.reset_sed_disk_password, id_, old.kmip_uid))
            kmip_uid = None

        row: dict[str, Any] = {
            "lunid": new.lunid,
            "number": new.number,
            "description": new.description,
            "hddstandby": new.hddstandby.title(),
            "advpowermgmt": new.advpowermgmt.title(),
            "bus": new.bus,
            "enclosure_slot": None,
            "kmip_uid": kmip_uid,
        }
        if new.enclosure is not None:
            row["enclosure_slot"] = new.enclosure.number * 1000 + new.enclosure.slot
        # The entry shows the KMIP copy of a password that the database does not hold. Writing that copy back
        # would make the next KMIP sync push it again, so the password is only written when it changes.
        if old_passwd != new_passwd:
            row["passwd"] = new_passwd

        await self._update(id_, row)

        if new.hddstandby != old.hddstandby or new.advpowermgmt != old.advpowermgmt:
            await power_management(self, new.name, new)

        if new_passwd and old_passwd != new_passwd:
            await self.call2(self.s.kmip.sync_sed_keys, [id_])

        return await self.get_instance(id_)

    async def copy_settings(
        self,
        old: DiskEntry,
        new_identifier: str,
        copy_settings: bool,
        copy_description: bool,
    ) -> None:
        update: dict[str, Any] = {}
        if copy_settings:
            update["advpowermgmt"] = old.advpowermgmt
            update["hddstandby"] = old.hddstandby
        if copy_description:
            update["description"] = old.description

        await self.call2(self.s.disk.update, new_identifier, validate(DiskUpdate, update))
