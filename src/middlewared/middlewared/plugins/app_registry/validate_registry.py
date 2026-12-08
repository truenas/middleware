from __future__ import annotations

from middlewared.utils.docker import DockerError, docker_request


def validate_registry_credentials(registry: str, username: str, password: str) -> bool:
    """
    Return True when the Docker daemon can log in to `registry` with these credentials.
    """
    try:
        docker_request('POST', '/auth', body={'username': username, 'password': password, 'serveraddress': registry})
    except (DockerError, OSError):
        return False

    return True
