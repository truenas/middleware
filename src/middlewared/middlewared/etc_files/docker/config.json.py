import json
import os
from typing import TYPE_CHECKING

from middlewared.plugins.app_registry.utils import generate_docker_auth_config
from middlewared.plugins.etc import FileShouldNotExist

if TYPE_CHECKING:
    from middlewared.main import Middleware
    from middlewared.plugins.etc import EtcService


def render(service: 'EtcService', middleware: 'Middleware') -> str:
    config = middleware.call_sync2(middleware.services.docker.config)
    if not config.pool:
        raise FileShouldNotExist()

    os.makedirs('/etc/docker', exist_ok=True)

    return json.dumps(generate_docker_auth_config(middleware.call_sync2(middleware.services.app.registry.query)))
