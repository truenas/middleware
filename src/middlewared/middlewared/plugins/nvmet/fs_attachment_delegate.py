from middlewared.common.attachment import LockableFSAttachmentDelegate
from middlewared.plugins.nvmet.namespace import NVMetNamespaceService


class NVMetNamespaceAttachmentDelegate(LockableFSAttachmentDelegate):
    name = 'nvmet'
    title = 'NVMe-oF Namespace'
    service = 'nvmet'
    service_class = NVMetNamespaceService
    resource_name = 'device_path'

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


async def setup(middleware):
    await middleware.call('pool.dataset.register_attachment_delegate', NVMetNamespaceAttachmentDelegate(middleware))
