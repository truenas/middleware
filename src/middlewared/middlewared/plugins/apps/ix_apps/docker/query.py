from collections import defaultdict
from itertools import chain, repeat
from typing import Any

from middlewared.utils.docker import PROJECT_KEY, DockerError, docker_connection, docker_request


def list_resources_by_project(project_name: str | None = None) -> dict[str, dict[str, list[Any]]]:
    retries = 2
    while retries > 0:
        try:
            return list_resources_by_project_internal(project_name)
        except DockerError as e:
            # A container can go away after it is listed and before it is inspected
            retries -= 1
            if e.status != 404 or retries == 0:
                raise

    raise ValueError(f'Could not list resources for project {project_name}')


def list_resources_by_project_internal(project_name: str | None = None) -> dict[str, dict[str, list[Any]]]:
    label_filter = {'label': [f'{PROJECT_KEY}={project_name}' if project_name else PROJECT_KEY]}
    with docker_connection() as conn:
        containers = [
            docker_request('GET', f'/containers/{container["Id"]}/json', conn=conn)
            for container in docker_request('GET', '/containers/json', {'all': 1, 'filters': label_filter}, conn=conn)
        ]
        networks = docker_request('GET', '/networks', {'filters': label_filter}, conn=conn)
        volumes = docker_request('GET', '/volumes', {'filters': label_filter}, conn=conn)['Volumes'] or []

    projects: defaultdict[str, dict[str, list[Any]]] = defaultdict(
        lambda: {'containers': [], 'networks': [], 'volumes': []}
    )

    for resource_type, resource in chain(
        zip(repeat('containers'), containers), zip(repeat('networks'), networks), zip(repeat('volumes'), volumes)
    ):
        labels = resource['Config']['Labels'] if resource_type == 'containers' else resource['Labels']
        projects[labels[PROJECT_KEY]][resource_type].append(resource)

    return projects
