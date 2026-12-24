from socket import sethostname
from typing import TYPE_CHECKING

from truenas_os_pyutils.io import atomic_write

from middlewared.service import CallError

if TYPE_CHECKING:
    from middlewared.main import Middleware
    from middlewared.plugins.etc import EtcService


def render(service: 'EtcService', middleware: 'Middleware') -> None:
    hostname = middleware.call_sync2(middleware.services.network.configuration.config).hostname_local

    with atomic_write("/etc/hostname", "w") as f:
        f.write(hostname)

    # set the new hostname in kernel
    try:
        sethostname(hostname)
    except Exception as e:
        raise CallError(f'Failed to set hostname: {e}')
