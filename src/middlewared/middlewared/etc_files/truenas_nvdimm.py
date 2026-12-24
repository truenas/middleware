from subprocess import run
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from middlewared.main import Middleware
    from middlewared.plugins.etc import EtcService


def render(service: 'EtcService', middleware: 'Middleware') -> None:
    try:
        run(['truenas-nvdimm.py'], check=True)
    except Exception as e:
        middleware.logger.error("truenas-nvdimm.py error:\n%s", e)
        raise
