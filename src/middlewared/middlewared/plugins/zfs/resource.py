from __future__ import annotations

# Methods named after builtins shadow them within the class body, so annotations after such a method
# must qualify the type through `builtins` to refer to the type rather than the method.
import builtins
from typing import TYPE_CHECKING, Any

from middlewared.api import Event, api_method
from middlewared.api.current import (
    PoolAttachment,
    PoolProcess,
    ZFSResourceAttachmentsArgs,
    ZFSResourceAttachmentsResult,
    ZFSResourceChecksumChoicesArgs,
    ZFSResourceChecksumChoicesResult,
    ZFSResourceCompressionChoicesArgs,
    ZFSResourceCompressionChoicesResult,
    ZFSResourceCreateArgs,
    ZFSResourceCreateArgsData,
    ZFSResourceCreateResult,
    ZFSResourceDestroyArgs,
    ZFSResourceDestroyArgsData,
    ZFSResourceDestroyResult,
    ZFSResourceEntry,
    ZFSResourceListAddedEvent,
    ZFSResourceListArgs,
    ZFSResourceListChangedEvent,
    ZFSResourceListRemovedEvent,
    ZFSResourceListResult,
    ZFSResourceProcessesArgs,
    ZFSResourceProcessesResult,
    ZFSResourcePromoteArgs,
    ZFSResourcePromoteArgsData,
    ZFSResourcePromoteResult,
    ZFSResourceQuery,
    ZFSResourceQueryArgs,
    ZFSResourceQueryResult,
    ZFSResourceRecommendedZvolBlocksizeArgs,
    ZFSResourceRecommendedZvolBlocksizeResult,
    ZFSResourceRecordsizeChoicesArgs,
    ZFSResourceRecordsizeChoicesResult,
    ZFSResourceRenameArgs,
    ZFSResourceRenameArgsData,
    ZFSResourceRenameResult,
    ZFSResourceSetArgs,
    ZFSResourceSetArgsData,
    ZFSResourceSetResult,
    ZFSResourceShareTypeChoicesArgs,
    ZFSResourceShareTypeChoicesResult,
)
from middlewared.service import Service, private
from middlewared.service.decorators import pass_thread_local_storage

from . import encryption_keys as _keys
from . import path_is_locked_impl as _path_is_locked
from . import resource_attachments as _attachments
from . import resource_create as _create
from . import resource_destroy as _destroy
from . import resource_info as _info
from . import resource_ops as _ops
from . import resource_processes as _processes
from . import resource_query as _query
from . import resource_set as _set
from . import share_presets as _share_presets
from .count_impl import ResourceCounts, count_resources_impl
from .destroy_impl import outside_clones_impl
from .encryption_service import ZFSResourceEncryptionService
from .prefetch import ZFSResourcePoolPrefetchService
from .snapshot import ZFSResourceSnapshotService, audit_target
from .userspace import ZFSResourceUserspaceService
from .utils import has_internal_path

if TYPE_CHECKING:
    from middlewared.common.attachment import FSAttachmentDelegate
    from middlewared.main import Middleware

__all__ = ("ZFSResourceService",)


def _audit_set(data: dict[str, Any]) -> str:
    names = set()
    for k, v in (data.get("properties") or {}).items():
        if v is not None:
            names.add(k)
    for k in data.get("user_properties") or {}:
        names.add(k)
    for k in data.get("inherit") or []:
        names.add(k)
    return audit_target(f"{data.get('path')} ({', '.join(sorted(names))})", data, "force_size")


class ZFSResourceService(Service):
    class Config:
        namespace = "zfs.resource"
        cli_private = True
        entry = ZFSResourceEntry
        events = [
            Event(
                name="zfs.resource.list",
                description=(
                    "Changes made to filesystems and volumes through this API or the zfs command. Destroying or "
                    "exporting a whole pool emits nothing for its datasets."
                ),
                roles=["ZFS_RESOURCE_READ"],
                models={
                    "ADDED": ZFSResourceListAddedEvent,
                    "CHANGED": ZFSResourceListChangedEvent,
                    "REMOVED": ZFSResourceListRemovedEvent,
                },
            )
        ]

    def __init__(self, middleware: Middleware):
        super().__init__(middleware)
        self.snapshot = ZFSResourceSnapshotService(middleware)
        self.encryption = ZFSResourceEncryptionService(middleware)
        self.pool = ZFSResourcePoolPrefetchService(middleware)
        self.userspace = ZFSResourceUserspaceService(middleware)

    @api_method(
        ZFSResourceListArgs,
        ZFSResourceListResult,
        roles=["ZFS_RESOURCE_READ"],
        check_annotations=True,
    )
    def list(self, data: ZFSResourceQuery) -> builtins.list[ZFSResourceEntry]:
        """
        List ZFS resources (datasets and volumes).

        To list snapshots, use :method:`zfs.resource.snapshot.list` instead.

        A validation error is raised when:

        - a snapshot path is supplied (use :method:`zfs.resource.snapshot.list`)
        - overlapping paths are supplied with ``get_children`` enabled or ``max_depth`` greater than 0

        Examples:

        List all resources with default properties:

        .. code:: json

            {}

        List specific resources:

        .. code:: json

            {"paths": ["tank/documents", "tank/media"]}

        List specific properties with children:

        .. code:: json

            {"paths": ["tank"], "properties": ["mounted", "compression", "used"], "get_children": true}

        Get a hierarchical view of resources:

        .. code:: json

            {"paths": ["tank"], "nest_results": true, "get_children": true}
        """
        return _query.list_resources(self.context, data)

    @api_method(
        ZFSResourceQueryArgs,
        ZFSResourceQueryResult,
        roles=["ZFS_RESOURCE_READ"],
        check_annotations=True,
        removed_in="v28",
    )
    def query(self, data: ZFSResourceQuery) -> builtins.list[ZFSResourceEntry]:
        """
        List ZFS resources (datasets and volumes) with flexible filtering options.
        """
        return _query.list_resources(self.context, data)

    @api_method(
        ZFSResourceChecksumChoicesArgs,
        ZFSResourceChecksumChoicesResult,
        roles=["ZFS_RESOURCE_READ"],
        check_annotations=True,
    )
    def checksum_choices(self) -> dict[str, str]:
        """
        Retrieve the checksum algorithms a ZFS resource may use.
        """
        return _info.checksum_choices()

    @api_method(
        ZFSResourceCompressionChoicesArgs,
        ZFSResourceCompressionChoicesResult,
        roles=["ZFS_RESOURCE_READ"],
        check_annotations=True,
    )
    def compression_choices(self) -> dict[str, str]:
        """
        Retrieve the compression algorithms a ZFS resource may use.
        """
        return _info.compression_choices()

    @api_method(
        ZFSResourceShareTypeChoicesArgs,
        ZFSResourceShareTypeChoicesResult,
        roles=["ZFS_RESOURCE_READ"],
        check_annotations=True,
    )
    def share_type_choices(self) -> dict[str, dict[str, str]]:
        """
        Retrieve the ``share_type`` presets :method:`zfs.resource.create` accepts and the native properties
        each one sets.

        A preset fills only the properties a request leaves unset. Sending one of them with a different value
        is refused. The preset is not stored, so compare the live properties returned by
        :method:`zfs.resource.list` to tell whether a filesystem still matches it.
        """
        return _share_presets.share_type_choices()

    @api_method(
        ZFSResourceRecordsizeChoicesArgs,
        ZFSResourceRecordsizeChoicesResult,
        roles=["ZFS_RESOURCE_READ"],
        check_annotations=True,
    )
    def recordsize_choices(self, pool_name: str | None) -> builtins.list[str]:
        """
        Retrieve the record sizes a filesystem may be given.

        The upper bound is the running kernel's ``zfs_max_recordsize``. Naming a pool narrows the lower
        bound too, since a dRAID pool needs a minimum of 128K to avoid wasting space on padding.
        """
        return _info.recordsize_choices(self.context, pool_name)

    @api_method(
        ZFSResourceRecommendedZvolBlocksizeArgs,
        ZFSResourceRecommendedZvolBlocksizeResult,
        roles=["ZFS_RESOURCE_READ"],
        check_annotations=True,
    )
    def recommended_zvol_blocksize(self, pool: str) -> str:
        """
        Retrieve the recommended ``volblocksize`` for a new volume on the given pool.

        The recommendation follows the widest data vdev of the pool, so a pool created with mismatched
        vdev geometry is sized for its largest one.

        Get the block size for pool "tank":

        .. code:: json

            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "zfs.resource.recommended_zvol_blocksize",
                "params": ["tank"]
            }
        """
        return _info.recommended_zvol_blocksize(self.context, pool)

    @api_method(
        ZFSResourceProcessesArgs,
        ZFSResourceProcessesResult,
        roles=["ZFS_RESOURCE_READ"],
        check_annotations=True,
    )
    def processes(self, path: str) -> builtins.list[PoolProcess]:
        """
        Retrieve the processes holding open files on the ZFS resource named by ``path``.

        A locked resource reports no processes, since nothing can have its contents open. An ``ENOENT``
        error is raised when the resource does not exist or is a protected internal resource.
        """
        return _processes.processes(self.context, path)

    @api_method(
        ZFSResourceAttachmentsArgs,
        ZFSResourceAttachmentsResult,
        roles=["ZFS_RESOURCE_READ"],
        check_annotations=True,
    )
    def attachments(self, path: str) -> builtins.list[PoolAttachment]:
        """
        Retrieve the shares, tasks and services that depend on the ZFS resource named by ``path``.

        A filesystem reports the consumers of it and its descendants; one whose mountpoint is ``legacy``
        reports nothing. A validation error is raised when the resource does not exist or is a
        protected internal resource (``ENOENT``).

        .. code:: json

            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "zfs.resource.attachments",
                "params": ["tank/work"]
            }
        """
        return _attachments.attachments(self.context, path)

    @private
    def kill_processes(self, oid: str, control_services: bool, max_tries: int = 5) -> None:
        _processes.kill_processes(self.context, oid, control_services, max_tries)

    @private
    def processes_using_paths(
        self,
        paths: builtins.list[str],
        include_paths: bool = False,
        include_middleware: bool = False,
        devices: builtins.list[int] | None = None,
    ) -> builtins.list[dict[str, Any]]:
        return _processes.processes_using_paths(self.context, paths, include_paths, include_middleware, devices)

    @private
    def register_attachment_delegate(self, delegate: FSAttachmentDelegate[Any]) -> None:
        _attachments.register(delegate)

    @private
    def attachments_with_path(
        self, path: str | None, check_parent: bool = False, exact_match: bool = False
    ) -> builtins.list[dict[str, Any]]:
        return _attachments.attachments_with_path(self.context, path, check_parent, exact_match)

    @private
    def unlocked_zvols_fast(
        self,
        filters: builtins.list[builtins.list[Any]] | None = None,
        options: dict[str, Any] | None = None,
        additional_information: builtins.list[str] | None = None,
    ) -> builtins.list[dict[str, Any]] | dict[str, Any] | int:
        return _ops.unlocked_zvols_fast(self.context, filters, options, additional_information)

    @private
    @pass_thread_local_storage
    def promote_impl(self, tls: Any, data: ZFSResourcePromoteArgsData) -> None:
        _ops.promote_impl(tls, data)
        if not has_internal_path(data.path):
            for entry in _query.list_impl(
                self.context, tls, ZFSResourceQuery(paths=[data.path], properties=["origin"])
            ):
                self.middleware.send_event(
                    "zfs.resource.list",
                    "CHANGED",
                    id=data.path,
                    fields={
                        "properties": entry["properties"],
                        "user_properties": None,
                        "inherited": [],
                        "descendants_affected": False,
                    },
                )

    @api_method(
        ZFSResourcePromoteArgs,
        ZFSResourcePromoteResult,
        roles=["ZFS_RESOURCE_WRITE"],
        audit="ZFS resource promote",
        audit_extended=lambda data: data.get("path"),
        check_annotations=True,
    )
    def promote(self, data: ZFSResourcePromoteArgsData) -> None:
        """
        Promote a cloned ZFS resource so that it no longer depends on the snapshot it was cloned from.

        The origin snapshot and every snapshot older than it move to the promoted resource, which makes the
        resource it was cloned from the dependent one instead. This is how a clone is made destroyable
        independently of its origin.

        A validation error is raised when the resource does not exist (``ENOENT``), is not a clone
        (``EINVAL``) or is a protected path (``EACCES``).

        Example:

        .. code:: json

            {"path": "tank/clone"}
        """
        self.call_sync2(self.s.zfs.resource.promote_impl, data)

    @private
    @pass_thread_local_storage
    def mount(
        self,
        tls: Any,
        filesystem: str,
        mountpoint: str | None = None,
        recursive: bool = False,
        mount_options: builtins.list[str] | None = None,
        force: bool = False,
        load_encryption_key: bool = False,
    ) -> None:
        """
        Mount a ZFS filesystem.

        Args:
            filesystem: The zfs filesystem to be mounted.
            mountpoint: Optional parameter to manually specify the mountpoint at
                which to mount the datasets. If this is omitted then the
                mountpoint specied in the ZFS mountpoint property will be used.
                Generally the mountpoint should be not be specified and the
                library user should rely on the ZFS mountpoint property.
            recursive: Recursively mount all child filesystems. Default is False.
            mount_options: List of mount options to use when mounting the ZFS dataset.
                These may be any of MNTOPT constants in the truenas_pylibzfs.constants
                module. Defaults to None.

                NOTE: it's generally preferable to set these as ZFS properties rather
                than overriding via mount options
            force: Redacted datasets and ones with the `canmount` property set to off
                will fail to mount without explicitly passing the force option.
                Defaults to False.
            load_encryption_key: Load keys for encrypted filesystems as they are being mounted. This is
                equivalent to executing zfs load-key before mounting it. Defaults to False.
        """
        _ops.mount(tls, filesystem, mountpoint, recursive, mount_options, force, load_encryption_key)

    @private
    @pass_thread_local_storage
    def unmount(
        self,
        tls: Any,
        filesystem: str,
        mountpoint: str | None = None,
        recursive: bool = False,
        force: bool = False,
        lazy: bool = False,
        unload_encryption_key: bool = False,
    ) -> None:
        """
        Unmount a ZFS filesystem.

        Args:
            filesystem: The zfs filesystem to be unmounted.
            mountpoint: Optional parameter to manually specify the mountpoint at
                which the dataset is mounted. This may be required for datasets with
                legacy mountpoints and is benefical if the mountpoint is known apriori.
            recursive: Unmount any children inheriting the mountpoint property.
            force: Forcefully unmount the file system, even if it is currently in use.
                Defaults to False.
            lazy: Perform a lazy unmount: make the mount unavailable for new accesses,
                immediately disconnect the filesystem and all filesystems mounted below
                it from each other and from the mount table, and actually perform the
                unmount when the mount ceases to be busy. Defaults to False.
            unload_encryption_key: Unload keys for any encryption roots unmounted by this operation.
                Defaults to False.
        """
        _ops.unmount(tls, filesystem, mountpoint, recursive, force, lazy, unload_encryption_key)

    @private
    @pass_thread_local_storage
    def unload_key(self, tls: Any, filesystem: str, recursive: bool = False, force_unmount: bool = False) -> None:
        """
        Unload the encryption key from ZFS.

        Args:
            filesystem: Unload the encryption key from ZFS, removing the ability to access the
                resource (filesystem or zvol) and all of its children that inherit the
                'keylocation' property. This requires that the resource is not currently
                open or mounted.
            recursive: Recursively unload encryption keys for any child resources of the
                parent.
            force_unmount: Forcefully unmount the resource before unloading the encryption key.
        """
        _ops.unload_key(tls, filesystem, recursive, force_unmount)

    @private
    @pass_thread_local_storage
    def path_is_locked(self, tls: Any, path: str) -> bool:
        """
        Whether `path` lies in a locked dataset or zvol. `path` may be `/dev/zvol/<zvol>`, `/mnt/<path>`
        (any parent dataset being locked counts) or a bare `<dataset>`, and a snapshot in any of those
        forms is locked when its dataset is.
        """
        return _path_is_locked.path_is_locked_impl(self.context, tls, path)

    @private
    @pass_thread_local_storage
    def rename_impl(self, tls: Any, data: ZFSResourceRenameArgsData) -> None:
        _ops.rename_impl(tls, data)
        _keys.rename_keys(self.context, data.current_name, data.new_name)
        self.middleware.call_hook_sync("dataset.post_rename", data.current_name, data.new_name)
        if not has_internal_path(data.current_name):
            self.middleware.send_event("zfs.resource.list", "REMOVED", id=data.current_name)
        if not has_internal_path(data.new_name):
            for entry in _query.list_impl(self.context, tls, ZFSResourceQuery(paths=[data.new_name], properties=None)):
                self.middleware.send_event("zfs.resource.list", "ADDED", id=data.new_name, fields=entry)

    @api_method(
        ZFSResourceRenameArgs,
        ZFSResourceRenameResult,
        roles=["ZFS_RESOURCE_WRITE"],
        audit="ZFS resource rename from",
        audit_extended=lambda data: f"{data.get('current_name')!r} to {data.get('new_name')!r}",
        check_annotations=True,
    )
    def rename(self, data: ZFSResourceRenameArgsData) -> None:
        """
        Rename a ZFS resource (filesystem or volume), remounting it at its new location.

        To rename snapshots, use :method:`zfs.resource.snapshot.rename` instead. A dataset rename can never
        be recursive; renaming a resource renames its descendants along with it.

        .. warning::

            Except for S3 buckets, no check is made whether the resource is in use. If it is used by services such
            as SMB, iSCSI, snapshot tasks, replication, or cloud sync, renaming it may cause disruptions or service
            failures. Proceed only if you are certain the resource is not in use.

        A validation error is raised when:

        - a snapshot path (containing ``@``) is supplied
        - the resource does not exist (``ENOENT``)
        - the new name is already taken (``EEXIST``)
        - either name is a protected path (``EACCES``)
        - the last component of the new name begins or ends with a space (``EINVAL``)
        - ``force`` is not set
        - an S3 bucket is configured on the resource or a dataset under it

        Example:

        .. code:: json

            {"current_name": "tank/documents", "new_name": "tank/archive", "force": true}
        """
        _ops.rename(self.context, data)

    @private
    @pass_thread_local_storage
    def list_impl(self, tls: Any, data: ZFSResourceQuery) -> builtins.list[dict[str, Any]]:
        return _query.list_impl(self.context, tls, data)

    @private
    @pass_thread_local_storage
    def count_impl(self, tls: Any) -> ResourceCounts:
        return count_resources_impl(tls)

    @private
    @pass_thread_local_storage
    def create_impl(self, tls: Any, data: ZFSResourceCreateArgsData) -> dict[str, Any]:
        return _create.create_impl(self.context, tls, data)

    @api_method(
        ZFSResourceCreateArgs,
        ZFSResourceCreateResult,
        roles=["ZFS_RESOURCE_WRITE"],
        audit="ZFS resource create",
        audit_extended=lambda data: audit_target(data.get("path"), data, "force_size"),
        check_annotations=True,
    )
    def create(self, data: ZFSResourceCreateArgsData) -> ZFSResourceEntry:
        """
        Create a ZFS resource (filesystem or volume) and mount it.

        Properties are given by native ZFS property name - exactly the names
        :method:`zfs.resource.list` returns - and are handed to ZFS as-is. The returned
        entry holds the values as canonicalized by ZFS, not the input.

        To create snapshots, use :method:`zfs.resource.snapshot.create` instead.

        A validation error is raised when:

        - a snapshot path (containing ``@``) is supplied
          (use :method:`zfs.resource.snapshot.create`)
        - the resource already exists (``EEXIST``)
        - the pool, or the parent dataset when ``create_ancestors`` is ``false``, does
          not exist (``ENOENT``)
        - the target is a pool root filesystem, the path is not a valid ZFS name,
          contains ``%`` or ends with a space (``EINVAL``)
        - the path references a protected internal resource, or the nearest existing
          ancestor is locked (``EACCES``)
        - a property outside the allowed creation set is supplied, or an allowed
          property is invalid for the resource type or has an invalid value, including
          a ``recordsize`` or ``volblocksize`` that is not a power of two within the
          supported range and a ``volsize`` that is not a multiple of the
          ``volblocksize`` (``EINVAL``)
        - an encryption or ZFS native sharing property is supplied through
          ``properties``, ``volsize`` is missing for a VOLUME, or a user property name
          lacks a colon (``EINVAL``)
        - ``encryption`` provides a hex key beneath a passphrase-encrypted parent, or
          would create an encryption root beneath an unencrypted dataset that itself
          sits inside an encrypted one (``EINVAL``)
        - a volume's ``volsize`` exceeds 80% of the available space and
          ``force_size`` is not set (``EINVAL``)
        - ``force_size`` is set for a FILESYSTEM (``EINVAL``)
        - the effective ``acltype`` and ``aclmode`` combination is unusable - a posix
          or off acltype requires a discard aclmode and a discard aclmode may not be
          combined with the nfsv4 acltype (``EINVAL``)
        - the nearest existing ancestor is readonly - the new filesystem could not be
          mounted beneath it (``EINVAL``)
        - deduplication is requested on a system that is not entitled to it - licensed
          systems must carry the DEDUP feature (``EINVAL``)
        - ``special_small_blocks`` is supplied while ZFS tiering is enabled - placement
          is managed with :method:`zfs.tier.dataset_set_tier` (``EINVAL``)
        - deduplication is requested for a filesystem whose data would be placed on the
          SPECIAL vdev (the PERFORMANCE tier) while ZFS tiering is enabled (``EINVAL``)
        - the path the new filesystem would mount at already exists (``EEXIST``)
        - ``share_type`` is sent for a VOLUME, conflicts with a sent property, or its ACL
          would be written to a readonly filesystem (``EINVAL``)

        A resource that cannot be mounted, or whose ACL cannot be applied, is kept, and
        the error names it; its encryption key is stored either way. Ancestors created by
        the call are kept.

        Examples:

        Create a filesystem:

        .. code:: json

            {"path": "tank/documents"}

        Create a filesystem with properties, creating missing ancestors:

        .. code:: json

            {
                "path": "tank/a/b/documents",
                "properties": {"compression": "lz4", "atime": "off"},
                "create_ancestors": true
            }

        Create a sparse 10GiB volume:

        .. code:: json

            {
                "path": "tank/vol1",
                "type": "VOLUME",
                "properties": {"volsize": 10737418240, "refreservation": "none"}
            }

        Create an encryption root with a generated key:

        .. code:: json

            {"path": "tank/secure", "encryption": {"generate_key": true}}

        Create an encryption root protected by a passphrase:

        .. code:: json

            {"path": "tank/private", "encryption": {"passphrase": "correct horse battery staple"}}

        Create a filesystem prepared for SMB sharing; :method:`zfs.resource.share_type_choices`
        lists the properties each ``share_type`` sets:

        .. code:: json

            {"path": "tank/smb", "share_type": "smb"}

        .. note::

            Volumes are thick-provisioned by default (``refreservation`` defaults to
            ``auto``, the volsize plus metadata and raidz/draid overhead, like ``zfs
            create -V``); set ``refreservation`` to ``none`` for a sparse volume.
            Filesystems default ``xattr`` to ``sa``.

        .. note::

            A resource created under an encrypted parent inherits that encryption
            unless ``encryption`` makes it its own encryption root. Hex keys
            (provided or generated) are stored by the system and may be
            retrieved with :method:`zfs.resource.encryption.export_key`; passphrases are never
            stored.
        """
        return _create.create(self.context, data)

    @private
    @pass_thread_local_storage
    def set_impl(self, tls: Any, data: ZFSResourceSetArgsData) -> dict[str, Any]:
        """
        Writes without validation. Changing ``mountpoint`` or a native share property remounts the filesystem;
        inheriting a user property removes it.
        """
        entry = _set.set_impl(tls, data)
        if not has_internal_path(data.path):
            self.middleware.send_event(
                "zfs.resource.list",
                "CHANGED",
                id=data.path,
                fields=_set.changed_fields(entry, data),
            )
        return entry

    @api_method(
        ZFSResourceSetArgs,
        ZFSResourceSetResult,
        roles=["ZFS_RESOURCE_WRITE"],
        audit="ZFS resource set",
        audit_extended=_audit_set,
        check_annotations=True,
    )
    def set(self, data: ZFSResourceSetArgsData) -> ZFSResourceEntry:
        """
        Change the properties of a ZFS resource (filesystem or volume).

        One request sets native properties, sets user properties and resets properties to their inherited
        value. Properties are given by native ZFS property name - exactly the names
        :method:`zfs.resource.list` returns - and are handed to ZFS as-is. The returned entry holds the
        values as canonicalized by ZFS, not the input.

        Inheriting a user property removes it. Inheriting ``acltype`` also inherits ``aclmode`` and
        ``aclinherit`` unless the request sets them, and setting ``acltype`` defaults them the way
        :method:`zfs.resource.create` does.

        A validation error is raised when:

        - a snapshot path (containing ``@``) is supplied (``EINVAL``)
        - the path references a protected internal resource (``EACCES``)
        - the resource does not exist (``ENOENT``)
        - nothing is set or inherited (``EINVAL``)
        - the same name is both set and inherited (``EINVAL``)
        - a name in ``inherit`` is neither a settable native property nor a user property name with a
          colon, or a user property name lacks a colon (``EINVAL``)
        - ``volsize`` is smaller than the volume's current size (``EINVAL``)
        - ``volsize`` is changed on a read-only (``EROFS``) or locked (``EACCES``) volume
        - ``volsize`` is not a multiple of the volume's ``volblocksize`` (``EINVAL``)
        - ``volsize`` exceeds 80% of the space available to the volume and ``force_size`` is not set (``EINVAL``)
        - a filesystem's ``refreservation`` would exceed its ``refquota``, or is ``auto`` (``EINVAL``)
        - ``force_size`` is set for a FILESYSTEM (``EINVAL``)
        - the effective ``acltype`` and ``aclmode`` combination is unusable - a posix or off acltype requires
          a discard aclmode and a discard aclmode may not be combined with the nfsv4 acltype (``EINVAL``)
        - ``special_small_blocks`` is set or inherited while ZFS tiering is enabled - placement is managed
          with :method:`zfs.tier.dataset_set_tier` (``EINVAL``)
        - deduplication is requested on a system that is not entitled to it, or for a filesystem whose data
          is placed on the SPECIAL vdev (the PERFORMANCE tier) while ZFS tiering is enabled (``EINVAL``)
        - a property is invalid for the resource type, is read-only, or has an invalid value (``EINVAL``)
        - ``acltype`` is changed on a filesystem hosting an enabled SMB share (``EINVAL``)
        - ``snapdev`` would hide a snapshot device backing an iSCSI extent, NVMe-oF namespace or VM disk (``EINVAL``)

        .. important:: A dependent service that fails to follow a ``volsize`` or ``readonly`` change fails the
           call, but the properties stay written.

        Examples:

        Set a property:

        .. code:: json

            {"path": "tank/documents", "properties": {"compression": "zstd"}}

        Reset a property to its inherited value:

        .. code:: json

            {"path": "tank/documents", "inherit": ["compression"]}

        Set one user property and remove another:

        .. code:: json

            {
                "path": "tank/documents",
                "user_properties": {"org.truenas:custom": "value"},
                "inherit": ["org.truenas:obsolete"]
            }
        """
        return _set.set(self.context, data)

    @private
    @pass_thread_local_storage
    def outside_clones(self, tls: Any, path: str) -> builtins.list[str]:
        return outside_clones_impl(tls, path)

    @private
    @pass_thread_local_storage
    def destroy_impl(
        self,
        tls: Any,
        path: str,
        recursive: bool = False,
        all_snapshots: bool = False,
        bypass: bool = False,
        defer: bool = False,
        destroy_clones: bool = False,
    ) -> None:
        """
        Internal implementation for destroying a ZFS resource.

        Raises `ZFSDestroyFailedException` when the destroy itself fails.

        Args:
            path: The path of the zfs resource to destroy.
            recursive: Recursively destroy all descedants as well as
                release any holds and destroy any snapshots.
            all_snapshots: If true, will delete all snapshots ONLY for the
                given zfs resource. Will not delete the resource itself.
            bypass: If true, will bypass the safety checks that prevent
                deleting zfs resources that are "protected".
                NOTE: This is only ever set by internal callers and is
                not exposed to the public API.
            defer: Rather than returning error if the given snapshot is ineligible for immediate destruction,
                mark it for deferred, automatic destruction once it becomes eligible.
            destroy_clones: Also destroy the clones that exist outside of `path`. A recursive destroy
                is refused without this if there are any.
        """
        _destroy.destroy_impl(self.context, tls, path, recursive, all_snapshots, bypass, defer, destroy_clones)

    @api_method(
        ZFSResourceDestroyArgs,
        ZFSResourceDestroyResult,
        roles=["ZFS_RESOURCE_DELETE"],
        audit="ZFS resource destroy",
        audit_extended=lambda data: audit_target(data.get("path"), data, "recursive", "destroy_clones"),
        check_annotations=True,
    )
    def destroy(self, data: ZFSResourceDestroyArgsData) -> None:
        """
        Destroy a ZFS resource (filesystem or volume), optionally recursing into its descendants.

        To destroy snapshots, use
        :method:`zfs.resource.snapshot.destroy` instead.

        .. warning::

            The shares, tasks, iSCSI extents, NVMe-oF namespaces, VM devices and apps that use the resource or
            any of its descendants are deleted before it is destroyed, once the request has passed validation.

        A validation error is raised when:

        - a snapshot path (containing ``@``) is supplied
          (use :method:`zfs.resource.snapshot.destroy`)
        - the resource does not exist (``ENOENT``)
        - the resource has children and ``recursive`` is ``false`` (``EBUSY``)
        - the resource has snapshots and ``recursive`` is ``false``
        - clones of the resource or of its descendants exist elsewhere in the pool and ``destroy_clones``
          is ``false`` (``ENOTEMPTY``)
        - the target is the pool's root filesystem
        - the path is absolute or ends with ``/``
        - the path references a protected internal resource

        Examples:

        Destroy a single filesystem:

        .. code:: json

            {"path": "tank/temp"}

        Recursively destroy a filesystem and all of its descendants:

        .. code:: json

            {"path": "tank/parent", "recursive": true}

        .. note::

            - Root filesystem destruction is not allowed for safety
            - Protected system paths cannot be destroyed via API
            - Datasets with snapshots require ``recursive`` to be ``true``
        """
        _destroy.destroy(self.context, data)
