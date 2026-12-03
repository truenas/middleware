from __future__ import annotations

import copy
from logging import Logger
import os
import typing

from truenas_os_pyutils.io import safe_open_raw

from middlewared.api.base.handler.accept import validate_model
from middlewared.api.current import ZFSResourceQuery
from middlewared.async_validators import check_path_resides_within_volume
from middlewared.plugins.zfs.zvol_utils import zvol_path_to_name
from middlewared.service import CallError, private, ValidationErrors
from middlewared.utils.service.path import check_path_service_write_allowed
from middlewared.utils.types import AuditCallback

from .storage_devices import IOTYPE_CHOICES
from .utils import ACTIVE_STATES

if typing.TYPE_CHECKING:
    from middlewared.main import Middleware
    from .device_factory import DeviceFactory


def unlink_raw_file(path: str) -> None:
    with safe_open_raw(os.path.dirname(path), os.O_DIRECTORY) as dir_fd:
        os.unlink(os.path.basename(path), dir_fd=dir_fd)


def truncate_raw_file(path: str, size: int) -> None:
    with safe_open_raw(path, os.O_WRONLY | os.O_CREAT) as fd:
        os.ftruncate(fd, size)


class DeviceMixin:
    device_factory: DeviceFactory
    get_instance: typing.Callable[[int], typing.Awaitable[dict[str, typing.Any]]]
    logger: Logger
    middleware: Middleware
    _config: typing.Any

    @property
    def _service_type(self) -> str:
        raise NotImplementedError

    async def _create_impl(self, data: dict[str, typing.Any]) -> dict[str, typing.Any]:
        data = await self._validate_device(data, update=False)
        data = await self._update_device(data)

        id_ = await self.middleware.call(
            'datastore.insert', self._config.datastore, data
        )
        await self.__reorder_devices(id_, data[self._service_type], data.get('order'))

        return await self.get_instance(id_)

    async def _update_impl(
        self,
        id_: int,
        data: dict[str, typing.Any],
        audit_callback: AuditCallback,
    ) -> dict[str, typing.Any]:
        device = await self.get_instance(id_)
        new = copy.deepcopy(device)
        new_attrs = data.pop('attributes', {})
        new.update(data)
        new['attributes'].update(new_attrs)
        audit_callback(new["attributes"]["dtype"])

        # We have to do this specially because of how we want to allow to optionally
        # update attributes dict
        # In the pydantic model, we have -> attributes: dict
        # This means that someone can send something wrong here and when we try
        # to make libvirt device out of it, it will error out before we actually validate
        # device itself
        validate_model(self._config.entry, new)
        new = await self._validate_device(new, device)
        new = await self._update_device(new, device)

        await self.middleware.call('datastore.update', self._config.datastore, id_, new)
        await self.__reorder_devices(id_, device[self._service_type], new.get('order'))

        return await self.get_instance(id_)

    async def _delete_impl(
        self,
        id_: int,
        options: dict[str, typing.Any],
        audit_callback: AuditCallback,
    ) -> bool:
        device = await self.get_instance(id_)
        audit_callback(device["attributes"]["dtype"])
        status = (
            await self.middleware.call(f'{self._service_type}.get_instance', device[self._service_type])
        )['status']
        if status['state'] in ACTIVE_STATES:
            raise CallError(
                f'Please stop/resume associated {self._service_type.upper()} before '
                f'deleting {self._service_type.upper()} device.'
            )

        try:
            await self._delete_resource(options, device)
        except CallError:
            if not options['force']:
                raise

        return bool(await self.middleware.call('datastore.delete', self._config.datastore, id_))

    async def __reorder_devices(self, id_: int, instance_id: int, order: int | None) -> None:
        if order is None:
            return
        filters = [(self._service_type, '=', instance_id), ('id', '!=', id_)]
        if await self.middleware.call(f'{self._service_type}.device.query', filters + [('order', '=', order)]):
            used_order = [order]
            for device in await self.middleware.call(
                f'{self._service_type}.device.query', filters, {'order_by': ['order']}
            ):
                if not device['order']:
                    continue

                if device['order'] not in used_order:
                    used_order.append(device['order'])
                    continue

                device['order'] = min(used_order) + 1
                while device['order'] in used_order:
                    device['order'] += 1
                used_order.append(device['order'])
                await self.middleware.call('datastore.update', self._config.datastore, device['id'], device)

    async def _delete_resource(self, options: dict[str, typing.Any], device: dict[str, typing.Any]) -> None:
        device_dtype = device['attributes']['dtype']
        if options['zvol']:
            if device_dtype != 'DISK':
                raise CallError('The device is not a disk and has no zvol to destroy.')
            if not device['attributes'].get('path', '').startswith('/dev/zvol'):
                raise CallError('Unable to destroy zvol as disk device has misconfigured path')
            zvol_id = zvol_path_to_name(device['attributes']['path'])
            if await self.middleware.call2(
                self.middleware.services.zfs.resource.query_impl, ZFSResourceQuery(paths=[zvol_id], properties=None)
            ):
                # FIXME: What about FS attachment? Also should we be stopping the vm only when
                # deleting an attachment ?
                await self.middleware.call2(self.middleware.services.zfs.resource.destroy_impl, zvol_id)
        if options['raw_file']:
            if device_dtype != 'RAW':
                raise CallError('Device is not of RAW type.')
            try:
                await self.middleware.run_in_thread(unlink_raw_file, device['attributes']['path'])
            except OSError:
                raise CallError(f'Failed to destroy {device["attributes"]["path"]}')

    async def _update_device(
        self,
        data: dict[str, typing.Any],
        old: dict[str, typing.Any] | None = None,
    ) -> dict[str, typing.Any]:
        device_dtype = data['attributes']['dtype']
        if device_dtype == 'DISK':
            create_zvol = data['attributes'].pop('create_zvol', False)

            if create_zvol:
                ds_options = {
                    'name': data['attributes'].pop('zvol_name'),
                    'type': 'VOLUME',
                    'volsize': data['attributes'].pop('zvol_volsize'),
                }

                self.logger.debug(f'Creating ZVOL {ds_options["name"]} with volsize {ds_options["volsize"]}')

                zvol_blocksize = await self.middleware.call(
                    'pool.dataset.recommended_zvol_blocksize', ds_options['name'].split('/', 1)[0]
                )
                ds_options['volblocksize'] = zvol_blocksize

                await self.middleware.call('pool.dataset.create', ds_options)
        elif device_dtype == 'RAW':
            path = data['attributes']['path']

            create = not data['attributes'].pop('exists')
            if old and path == old['attributes'].get('path'):
                create = False

            if create or (old and old['attributes']['size'] != data['attributes']['size']):
                try:
                    await self.middleware.run_in_thread(truncate_raw_file, path, data['attributes']['size'])
                except OSError as e:
                    raise CallError(f'Failed to create or update raw file {path}: {e.strerror}')

        return data

    async def _validate_device(
        self,
        device: dict[str, typing.Any],
        old: dict[str, typing.Any] | None = None,
        update: bool = True,
    ) -> dict[str, typing.Any]:
        svc_instance = await self.middleware.call(f'{self._service_type}.get_instance', device[self._service_type])
        verrors = ValidationErrors()
        if old and old['attributes']['dtype'] != device['attributes']['dtype']:
            verrors.add('attributes.dtype', 'Device type cannot be changed')
        verrors.check()

        device_adapter = self.device_factory.get_device_adapter(device)
        await self.middleware.run_in_thread(device_adapter.validate, old, svc_instance, update)
        return device

    async def _disk_choices(self) -> dict[str, str]:
        out = {}
        zvols = await self.middleware.call2(
            self.middleware.services.zfs.resource.unlocked_zvols_fast, [
                ['OR', [['attachment', '=', None], ['attachment.method', '=', f'{self._service_type}.device.query']]],
                ['ro', '=', False],
            ],
            {}, ['ATTACHMENT', 'RO']
        )

        for zvol in zvols:
            out[zvol['path']] = zvol['name']

        return out

    def _iotype_choices(self) -> dict[str, str]:
        return {key: key for key in IOTYPE_CHOICES}

    @private
    async def validate_path_field(self, verrors: ValidationErrors, schema: str, path: str) -> None:
        await check_path_resides_within_volume(verrors, self.middleware, schema, path)
        await check_path_service_write_allowed(verrors, self.middleware, schema, path, beneath=False)

    @private
    async def register_pylibvirt_device(
        self,
        device_key: str,
        device_klass: typing.Any,
        delegate_klass: typing.Any,
    ) -> None:
        self.device_factory.register(device_key, device_klass, delegate_klass)

    @private
    def get_pylibvirt_device(self, device_data: dict[str, typing.Any]) -> typing.Any:
        return self.device_factory.get_device(device_data)
