from __future__ import annotations

from types import MappingProxyType
from typing import TYPE_CHECKING, Any

from truenas_pylibzfs import VDevType, ZFSProperty, ZPOOLProperty, ZPOOLValidationError, create_vdev_spec

from middlewared.api.base import dump
from middlewared.service_exception import ValidationError

from .create_rules import SCHEMA

if TYPE_CHECKING:
    from collections.abc import Mapping

    from truenas_pylibzfs import libzfs_types

    from middlewared.api.current import ZpoolCreate, ZpoolCreateVdev

    from .create_rules import CreateContext

__all__ = ("create_pool", "destroy_impl")

# Topology key of the request -> ZFS.create_pool() argument
VDEV_ARGUMENTS = MappingProxyType(
    {
        "data": "storage_vdevs",
        "log": "log_vdevs",
        "special": "special_vdevs",
        "dedup": "dedup_vdevs",
        "cache": "cache_vdevs",
        "spares": "spare_vdevs",
    }
)


def _vdev_specs(entry: ZpoolCreateVdev | str, devices: Mapping[str, str]) -> list[Any]:
    """The specs one topology entry becomes. A ``disk`` entry is one top-level vdev per disk."""
    disks = [entry] if isinstance(entry, str) else entry.disks
    leaves = [create_vdev_spec(vdev_type=VDevType.DISK, name=devices[disk]) for disk in disks]
    if isinstance(entry, str) or entry.type == "disk":
        return leaves

    name = None
    if entry.type.startswith("draid"):
        # without the data disks ZFS picks them, as `zpool create` does
        data = "" if entry.draid_data_disks is None else f"{entry.draid_data_disks}d:"
        name = f"{data}{entry.draid_spare_disks}s"
    return [create_vdev_spec(vdev_type=VDevType(entry.type), name=name, children=leaves)]


def create_pool(
    lzh: libzfs_types.ZFS, data: ZpoolCreate, ctx: CreateContext, devices: Mapping[str, str], dry_run: bool = False
) -> None:
    """Create the pool or, with ``dry_run``, only have ZFS judge the request.

    ``devices`` maps each disk to the device the pool is built on. A dry run never opens them, so before the disks
    are formatted their names will do. A refusal is reported on the request field it concerns.
    """
    vdevs: dict[str, Any] = {}
    fields: dict[str, list[str]] = {}  # the request field each spec came from
    for root, argument in VDEV_ARGUMENTS.items():
        vdevs[argument] = []
        fields[argument] = []
        for i, entry in enumerate(getattr(data.topology, root)):
            field = f"topology.{root}.{i}"
            try:
                specs = _vdev_specs(entry, devices)
            except ZPOOLValidationError as e:
                raise ValidationError(f"{SCHEMA}.{field}", e.reason) from e
            vdevs[argument].extend(specs)
            fields[argument].extend([field] * len(specs))

    # a property left as None is not sent so ZFS applies its own default
    properties = dump(ctx.properties, exclude_none=True)
    filesystem_properties = dump(ctx.filesystem_properties, exclude_none=True)
    try:
        lzh.create_pool(
            name=data.name,
            **vdevs,
            properties={ZPOOLProperty[k.upper()]: str(v) for k, v in properties.items()},
            filesystem_properties={ZFSProperty[k.upper()]: str(v) for k, v in filesystem_properties.items()},
            force=data.force_topology,
            dry_run=dry_run,
        )
    except ZPOOLValidationError as e:
        # the other arguments are request fields of the same name
        field = e.argument if e.index is None else fields[e.argument][e.index]
        raise ValidationError(f"{SCHEMA}.{field}", e.reason) from e


def destroy_impl(lzh: libzfs_types.ZFS, name: str, force: bool = False) -> None:
    """Destroy a pool. ``force`` unmounts its datasets even while they are busy, as ``zpool destroy -f`` does."""
    lzh.destroy_pool(name=name, force=force)
