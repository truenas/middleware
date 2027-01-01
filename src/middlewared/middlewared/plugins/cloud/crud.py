from __future__ import annotations

import shlex
from typing import Any, Protocol

from middlewared.api.base import dump, model, updated, validate
from middlewared.api.base.fields import specs
from middlewared.api.current import (
    CloudSyncOptions,
    CloudTaskAttributes,
    CloudTaskAttributesBase,
    CredentialsEntry,
    ZFSResourceQuery,
)
from middlewared.plugins.cloud.rclone.base import BaseRcloneRemote
from middlewared.plugins.cloud.remotes import REMOTES
from middlewared.plugins.zfs.utils import has_internal_path
from middlewared.plugins.zfs.zvol_utils import zvol_path_to_name
from middlewared.service import CallError, SharingTaskServicePart
from middlewared.service_exception import InstanceNotFound, ValidationErrors


def task_attributes[T](remote: BaseRcloneRemote[T]) -> list[str]:
    attributes = []

    if remote.buckets:
        attributes.append("bucket")

    attributes.append("folder")

    if remote.fast_list:
        attributes.append("fast_list")

    attributes += remote.task_attributes

    return attributes


def validate_task_attributes[T](
    remote: BaseRcloneRemote[T],
    attributes: dict[str, Any],
) -> CloudTaskAttributes:
    """Accept only the attributes that the provider has."""
    wanted = task_attributes(remote)
    others = tuple(spec.name for spec in specs(CloudTaskAttributesBase) if spec.name not in wanted)
    allowed = model(omit=others)(type("CloudTaskAttributes", (CloudTaskAttributesBase,), {"__module__": __name__}))
    return validate(CloudTaskAttributes, dump(validate(allowed, attributes), secrets=True))


class HasCredentials(Protocol):
    @property
    def credentials(self) -> int | CredentialsEntry: ...


class RunnableCloudTask(HasCredentials, Protocol):
    args: str
    attributes: CloudTaskAttributes


class CloudTaskBase(Protocol):
    args: str
    attributes: CloudTaskAttributes
    dataset: Any
    relative_path: Any
    enabled: bool
    snapshot: bool
    path: str
    pre_script: str
    post_script: str


class CloudTaskEntry(CloudTaskBase, Protocol):
    id: int

    @property
    def credentials(self) -> CredentialsEntry: ...


class CloudTaskCreate(CloudTaskBase, Protocol):
    @property
    def credentials(self) -> int: ...


class CloudTaskUpdate(CloudTaskCreate, Protocol):
    pass


class CloudTaskServiceMixin[
    EntryT: CloudTaskEntry,
    CreateT: CloudTaskCreate,
    UpdateT: CloudTaskUpdate,
](SharingTaskServicePart[EntryT]):
    __slots__ = ()

    allow_zvol = False
    schema_prefix: str

    async def do_create(self, data: CreateT, options: CloudSyncOptions | None = None) -> EntryT:
        compressed = await self.to_thread(self._validate_and_compress, f"{self.schema_prefix}_create", data, options)
        entry = await self._create(compressed)
        await (await self.call2(self.s.service.control, "RESTART", "cron")).wait(raise_error=True)
        return entry

    async def do_update(self, id_: int, data: UpdateT, options: CloudSyncOptions | None = None) -> EntryT:
        old = await self.get_instance(id_)
        new = updated(old, data)
        compressed = await self.to_thread(self._validate_and_compress, f"{self.schema_prefix}_update", new, options)
        entry = await self._update(id_, compressed)
        await (await self.call2(self.s.service.control, "RESTART", "cron")).wait(raise_error=True)
        return entry

    async def do_delete(self, id_: int) -> None:
        await self._pre_delete(id_)
        await self._delete(id_)
        await (await self.call2(self.s.service.control, "RESTART", "cron")).wait(raise_error=True)

    async def _pre_delete(self, id_: int) -> None:
        raise NotImplementedError

    def _validate_and_compress(
        self,
        schema: str,
        entry: EntryT | CreateT,
        options: CloudSyncOptions | None = None,
    ) -> dict[str, Any]:
        verrors = ValidationErrors()
        self._validate(verrors, schema, entry, options)
        verrors.check()

        data = dump(entry, secrets=True)
        data["dataset"] = entry.dataset
        data["relative_path"] = entry.relative_path
        data.pop(self.locked_field, None)
        data.pop("job", None)
        if isinstance(data["credentials"], dict):
            data["credentials"] = data["credentials"]["id"]

        return data

    def _credential_id(self, entry: HasCredentials) -> int:
        return entry.credentials if isinstance(entry.credentials, int) else entry.credentials.id

    def _get_credentials(self, credentials_id: int) -> CredentialsEntry | None:
        try:
            return self.call_sync2(self.s.cloudsync.credentials.get_instance, credentials_id)
        except InstanceNotFound:
            return None

    def _basic_validate(self, verrors: ValidationErrors, name: str, entry: EntryT | CreateT) -> None:
        try:
            shlex.split(entry.args)
        except ValueError as e:
            verrors.add(f"{name}.args", f"Parse error: {e.args[0]}")
            return

        credentials = self._get_credentials(self._credential_id(entry))
        if not credentials:
            verrors.add(f"{name}.credentials", "Invalid credentials")
            return

        remote = REMOTES[credentials.provider.type]

        try:
            attributes = validate_task_attributes(remote, dump(entry.attributes, secrets=True))
        except ValidationErrors as e:
            verrors.add_child(f"{name}.attributes", e)
        else:
            remote.validate_task_basic(attributes, credentials.provider, verrors)
            entry.attributes = attributes

    def _validate(
        self,
        verrors: ValidationErrors,
        name: str,
        entry: EntryT | CreateT,
        options: CloudSyncOptions | None = None,
    ) -> None:
        self._basic_validate(verrors, name, entry)

        if not verrors:
            credentials = self._get_credentials(self._credential_id(entry))
            assert credentials is not None

            remote = REMOTES[credentials.provider.type]

            remote.validate_task_full(entry.attributes, credentials.provider, verrors)

        if self.allow_zvol and (
            path := self.middleware.run_coroutine(self.get_path_field(entry))  # type: ignore[arg-type]
        ).startswith("/dev/zvol/"):
            entry.dataset = None
            entry.relative_path = None
            zvol = zvol_path_to_name(path)
            zz = self.call_sync2(self.s.zfs.resource.list_impl, ZFSResourceQuery(paths=[zvol], properties=None))
            if not zz:
                verrors.add(f"{name}.{self.path_field}", "Volume does not exist")
            elif not zz[0]["type"] == "VOLUME":
                verrors.add(f"{name}.{self.path_field}", f"{zvol!r} is not a volume")
            elif has_internal_path(zz[0]["name"]):
                verrors.add(f"{name}.{self.path_field}", f"{zvol!r} is an invalid location")
            else:
                try:
                    self.call_sync2(self.s.cloud_backup.validate_zvol, path)
                except CallError as e:
                    verrors.add(f"{name}.{self.path_field}", e.errmsg)
        else:
            # a cloud backup has no direction
            path_data: dict[str, Any] = {
                self.path_field: entry.path,
                "direction": getattr(entry, "direction", None),
                "enabled": entry.enabled,
            }
            self.middleware.run_coroutine(self.validate_path_field(path_data, name, verrors, split_path=True))
            entry.dataset = path_data.get("dataset")
            entry.relative_path = path_data.get("relative_path")

        if entry.snapshot and entry.path.startswith("/mnt/"):
            dataset_name = entry.path.removeprefix("/mnt/")
            for i in self.call_sync2(
                self.s.zfs.resource.list_impl,
                ZFSResourceQuery(paths=[dataset_name], properties=None, get_children=True),
            ):
                if i["name"] == dataset_name:
                    continue

                if i["type"] == "FILESYSTEM":
                    verrors.add(
                        f"{name}.snapshot", "This option is only available for datasets that have no further nesting"
                    )
                    break
