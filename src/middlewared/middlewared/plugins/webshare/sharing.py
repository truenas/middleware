from __future__ import annotations

from typing import TYPE_CHECKING

from middlewared.api import api_method
from middlewared.api.current import (
    FilesystemCompatibilityPathConsumer,
    SharingWebshareCreate,
    SharingWebshareCreateArgs,
    SharingWebshareCreateResult,
    SharingWebshareDeleteArgs,
    SharingWebshareDeleteResult,
    SharingWebshareEntry,
    SharingWebshareOptions,
    SharingWebsharePathCompatibilityChecksArgs,
    SharingWebsharePathCompatibilityChecksResult,
    SharingWebshareUpdate,
    SharingWebshareUpdateArgs,
    SharingWebshareUpdateResult,
)
from middlewared.service import GenericSharingService
from middlewared.utils.types import AuditCallback

from .sharing_crud import SharingWebsharePart

if TYPE_CHECKING:
    from middlewared.main import Middleware


__all__ = ('SharingWebshareService',)


class SharingWebshareService(GenericSharingService[SharingWebshareEntry]):
    _svc_part: SharingWebsharePart

    share_task_type = 'Webshare'

    class Config:
        namespace = 'sharing.webshare'
        cli_namespace = 'sharing.webshare'
        role_prefix = 'SHARING_WEBSHARE'
        generic = True
        entry = SharingWebshareEntry

    def __init__(self, middleware: Middleware) -> None:
        super().__init__(middleware)
        self._svc_part = SharingWebsharePart(self.context)

    @api_method(
        SharingWebshareCreateArgs, SharingWebshareCreateResult,
        audit='Webshare share create',
        audit_extended=lambda data, options=None: data['name'],
        check_annotations=True,
    )
    async def do_create(
        self, data: SharingWebshareCreate, options: SharingWebshareOptions = SharingWebshareOptions()
    ) -> SharingWebshareEntry:
        """
        Create a Webshare share that exposes a local ZFS path over the Webshare protocol.

        The shared ``path`` must reside under ``/mnt/`` within a ZFS pool. At most one share may set
        ``is_home_base`` to ``true`` to serve as the base path for user home directories.
        """
        return await self._svc_part.do_create(data, options)

    @api_method(
        SharingWebshareUpdateArgs, SharingWebshareUpdateResult,
        audit='Webshare share update',
        audit_callback=True,
        check_annotations=True,
    )
    async def do_update(
        self,
        audit_callback: AuditCallback,
        id_: int,
        data: SharingWebshareUpdate,
        options: SharingWebshareOptions = SharingWebshareOptions(),
    ) -> SharingWebshareEntry:
        """
        Update the Webshare share identified by ``id``.

        Only one share may set ``is_home_base`` to ``true`` to serve as the base path for user home directories.
        """
        return await self._svc_part.do_update(audit_callback, id_, data, options)

    @api_method(
        SharingWebshareDeleteArgs, SharingWebshareDeleteResult,
        audit='Webshare share delete',
        audit_callback=True,
        check_annotations=True,
    )
    async def do_delete(self, audit_callback: AuditCallback, id_: int) -> None:
        """
        Delete the Webshare share identified by ``id``. This disconnects Webshare clients
        that are accessing the share.
        """
        await self._svc_part.do_delete(audit_callback, id_)

    @api_method(
        SharingWebsharePathCompatibilityChecksArgs,
        SharingWebsharePathCompatibilityChecksResult,
        roles=["SHARING_WEBSHARE_READ"],
        check_annotations=True,
    )
    async def path_compatibility_checks(
        self, paths: list[str]
    ) -> dict[str, list[FilesystemCompatibilityPathConsumer]]:
        """
        Return the consumers that conflict with a Webshare share on each of ``paths``.

        Call this before :method:`sharing.webshare.create` or :method:`sharing.webshare.update` to show the user the
        consumers that make the call fail without ``force_path_conflicts``.
        """
        return await self.call2(self.s.filesystem.compatibility.checks, paths, "sharing.webshare")
