import os

from middlewared.common.attachment import LockableFSAttachmentDelegate
from middlewared.plugins.nvmet.namespace import NVMetNamespaceService
from middlewared.plugins.zfs.zvol_utils import zvol_path_to_name
from middlewared.service_exception import ValidationError


class NVMetNamespaceAttachmentDelegate(LockableFSAttachmentDelegate):
    name = 'nvmet'
    title = 'NVMe-oF Namespace'
    service = 'nvmet'
    service_class = NVMetNamespaceService
    resource_name = 'device_path'
    set_triggers = frozenset({'volsize', 'snapdev'})

    async def restart_reload_services(self, attachments):
        await self.middleware.call('nvmet.global.reload')

    async def toggle(self, attachments, enabled):
        # `nvmet.namespace.stop` ignores a namespace whose row is already disabled, so the live
        # namespace must go down before the base method clears the flag
        if not enabled:
            await self.stop(attachments)
        await super().toggle(attachments, enabled)

    async def stop(self, attachments):
        await self._lock_or_unlock(attachments, 'stop')

    async def start(self, attachments):
        await self._lock_or_unlock(attachments, 'start')

    async def _lock_or_unlock(self, attachments, action):
        for attachment in attachments:
            try:
                await self.middleware.call(f'nvmet.namespace.{action}', attachment['id'])
            except Exception as e:
                self.middleware.logger.warning('Unable to %s %r: %s', action, attachment['id'], e)

    def validate_set(self, state):
        if not state.snapshot_devices or not state.changed('snapdev') or state.effective('snapdev') != 'hidden':
            return

        namespaces = self.middleware.call_sync(
            'nvmet.namespace.query', [['device_type', '=', 'ZVOL']], {'select': ['device_path']}
        )
        for ns in namespaces:
            if zvol_path_to_name(os.path.join('/dev', ns['device_path'])) in state.snapshot_devices:
                raise ValidationError(
                    state.attribute('snapdev'),
                    f'{state.path!r} has snapshots which have attachments being used. Before marking it '
                    'as HIDDEN, remove attachment usages.',
                )

    def after_set(self, state):
        if state.type != 'VOLUME':
            return
        if state.changed('volsize'):
            self.middleware.call_sync('nvmet.namespace.resync_lun_size_for_zvol', state.path)


async def setup(middleware):
    await middleware.call2(
        middleware.services.zfs.resource.register_attachment_delegate, NVMetNamespaceAttachmentDelegate(middleware)
    )
