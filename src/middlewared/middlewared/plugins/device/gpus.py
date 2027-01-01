from __future__ import annotations

from typing import TYPE_CHECKING

from truenas_pylibvirt.utils.gpu import get_gpus as get_system_gpus

from middlewared.api.base import validate
from middlewared.api.current import GPUInfo

if TYPE_CHECKING:
    from middlewared.service import ServiceContext


def get_gpus(context: ServiceContext) -> list[GPUInfo]:
    to_isolate_gpus = context.call_sync2(context.s.system.advanced.config).isolated_gpu_pci_ids
    return [
        validate(GPUInfo, gpu | {"available_to_host": gpu["addr"]["pci_slot"] not in to_isolate_gpus})
        for gpu in get_system_gpus()
    ]
