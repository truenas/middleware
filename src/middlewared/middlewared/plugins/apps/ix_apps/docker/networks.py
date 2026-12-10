from typing import Any

from middlewared.utils.docker import docker_request

from .casing import convert_case_for_dict_or_list


def list_networks() -> list[dict[str, Any]]:
    networks = []
    for network in docker_request('GET', '/networks'):
        attrs = network | {'short_id': network['Id'][:12]}
        attrs['enable_ipv6'] = attrs.pop('EnableIPv6', False)
        networks.append(convert_case_for_dict_or_list(attrs))

    return networks
