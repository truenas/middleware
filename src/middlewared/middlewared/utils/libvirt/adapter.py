from __future__ import annotations

from typing import TYPE_CHECKING, Any

from middlewared.api.base import dump, validate
from middlewared.service_exception import ValidationErrors

if TYPE_CHECKING:
    from truenas_pylibvirt.device.base import Device

    from .delegate import DeviceDelegate


class DeviceAdapter:

    def __init__(self, device: Device, data: dict[str, Any]):
        self.pylibvirt_device = device
        self.delegate: DeviceDelegate = device.device_delegate  # type: ignore  # FIXME
        self.data = data

    def validate(
        self, old: dict[str, Any] | None = None, instance: dict[str, Any] | None = None, update: bool = True
    ) -> None:
        verrors = ValidationErrors()

        attributes: Any = validate(self.delegate.schema_model, self.data['attributes'])
        self.data['attributes'] = dump(attributes, secrets=True)

        device_errors = self.pylibvirt_device.validate()
        for field, error in device_errors:
            verrors.add(f'attributes.{field}', error)

        self.delegate.validate_middleware(self.data, verrors, old, instance, update)

        verrors.check()
