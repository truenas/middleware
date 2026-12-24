import subprocess
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from middlewared.main import Middleware
    from middlewared.plugins.etc import EtcService


def fstab_configuration(middleware: 'Middleware') -> None:
    for command in [
        ['systemctl', 'daemon-reload'],
        ['systemctl', 'restart', 'local-fs.target'],
    ]:
        ret = subprocess.run(command, capture_output=True)
        if ret.returncode:
            middleware.logger.debug(f'Failed to execute "{" ".join(command)}": {ret.stderr.decode()}')


def render(service: 'EtcService', middleware: 'Middleware') -> None:
    fstab_configuration(middleware)
