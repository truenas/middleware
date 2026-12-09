from collections import defaultdict
from typing import Any

from middlewared.utils.docker import PROJECT_KEY, DockerError, docker_connection, docker_request


def get_default_stats() -> defaultdict[str, dict[str, Any]]:
    return defaultdict(lambda: {
        'cpu_usage': 0,
        'memory': 0,
        'networks': defaultdict(lambda: {'rx_bytes': 0, 'tx_bytes': 0}),
        'blkio': {'read': 0, 'write': 0},
    })


def list_resources_stats_by_project(project_name: str | None = None) -> dict[str, dict[str, Any]]:
    retries = 2
    while retries > 0:
        # We do this because when an app is being stopped, we can run into a race condition
        # where the container got listed but when we queried it's stats we were not able
        # to get them as the container by that time had been nuked (this is similar to what we
        # do when we list resources by project)
        try:
            return list_resources_stats_by_project_internal(project_name)
        except DockerError:
            retries -= 1
            if retries == 0:
                raise
    raise RuntimeError("unreachable")


def list_resources_stats_by_project_internal(project_name: str | None = None) -> dict[str, dict[str, Any]]:
    projects = get_default_stats()
    label_filter = {'label': [f'{PROJECT_KEY}={project_name}' if project_name else PROJECT_KEY]}
    with docker_connection() as conn:
        for container in docker_request('GET', '/containers/json', {'all': 1, 'filters': label_filter}, conn=conn):
            stats = docker_request(
                'GET', f'/containers/{container["Id"]}/stats', {'stream': 'false', 'one-shot': 'true'}, conn=conn
            )
            project = (container['Labels'] or {}).get(PROJECT_KEY)
            if not project:
                continue

            blkio_container_stats = stats.get('blkio_stats', {}).get('io_service_bytes_recursive') or {}
            project_stats = projects[project]
            project_stats['cpu_usage'] += stats.get('cpu_stats', {}).get('cpu_usage', {}).get('total_usage', 0)
            project_stats['memory'] += stats.get('memory_stats', {}).get('usage', 0)
            for entry in filter(lambda x: x['op'] in ('read', 'write'), blkio_container_stats):
                project_stats['blkio'][entry['op']] += entry['value']
            for net_name, net_values in stats.get('networks', {}).items():
                project_stats['networks'][net_name]['rx_bytes'] += net_values.get('rx_bytes', 0)
                project_stats['networks'][net_name]['tx_bytes'] += net_values.get('tx_bytes', 0)

    return projects
