from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from middlewared.main import Middleware
    from middlewared.plugins.etc import EtcService


def render(service: 'EtcService', middleware: 'Middleware') -> None:
    middleware.call_sync2(middleware.services.system.security.configure_fips)
