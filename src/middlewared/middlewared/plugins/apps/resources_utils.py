from typing import Any

from middlewared.api.base import dump
from middlewared.api.current import GPUInfo


def get_gpu_base_dict() -> dict[str, Any]:
    return {
        'vendor': '',
        'description': '',
        'error': None,
        'vendor_specific_config': {},
        'gpu_details': {},
        'pci_slot': None,
    }


def get_normalized_gpu_choices(
    all_gpus_info: list[GPUInfo], nvidia_gpus: dict[str, Any],
) -> list[dict[str, Any]]:
    gpus_by_slot = {gpu.addr.pci_slot: gpu for gpu in all_gpus_info}
    gpus: list[dict[str, Any]] = []
    for pci_slot, gpu_info in gpus_by_slot.items():
        gpu_config = get_gpu_base_dict() | {
            'vendor': gpu_info.vendor,
            'description': gpu_info.description,
            'gpu_details': dump(gpu_info),
            'pci_slot': pci_slot,
        }
        gpus.append(gpu_config)

        if gpu_info.vendor == 'NVIDIA':
            if pci_slot not in nvidia_gpus:
                gpu_config.update({
                    'error': 'Unable to locate GPU details from procfs',
                })
                continue

            nvidia_gpu = nvidia_gpus[pci_slot]
            error = None
            if not nvidia_gpu.get('gpu_uuid'):
                error = 'GPU UUID not found'
            elif '?' in nvidia_gpu['gpu_uuid']:
                error = 'Malformed GPU UUID found'
            if error:
                gpu_config.update({
                    'error': error,
                    'nvidia_gpu_details': nvidia_gpu,
                })
                continue

            gpu_config.update({
                'vendor_specific_config': {
                    'uuid': nvidia_gpu['gpu_uuid'],
                },
                'description': nvidia_gpu.get('model') or gpu_config['description'],
            })

        if not gpu_info.available_to_host:
            gpu_config.update({
                'error': 'GPU not available to host',
            })

    return gpus
