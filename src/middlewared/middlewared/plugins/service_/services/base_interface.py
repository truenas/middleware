from typing import TYPE_CHECKING
if TYPE_CHECKING:
    from .base_state import ServiceState


class ServiceInterface:
    name = NotImplemented

    etc = []
    restartable = False  # Implements `restart` method instead of `stop` + `start`
    reloadable = False  # Implements `reload` method
    deprecated = False  # Alert if service is running
    may_run_on_standby = True  # should be allowed to run on HA standby

    def __init__(self, middleware):
        self.middleware = middleware

    async def get_state(self) -> 'ServiceState':
        raise NotImplementedError

    async def get_unit_state(self):
        raise NotImplementedError

    async def become_active(self):
        raise NotImplementedError

    async def become_standby(self):
        raise NotImplementedError

    async def check_configuration(self):
        pass

    async def start(self):
        raise NotImplementedError

    async def before_start(self):
        pass

    async def after_start(self):
        pass

    async def stop(self):
        raise NotImplementedError

    async def before_stop(self):
        pass

    async def after_stop(self):
        pass

    async def restart(self):
        raise NotImplementedError

    async def before_restart(self):
        pass

    async def after_restart(self):
        pass

    async def reload(self):
        raise NotImplementedError

    async def before_reload(self):
        pass

    async def after_reload(self):
        pass

    async def systemd_enabled_units(self, config_db=None):
        """
        Units to enable at boot when this service is enabled.  Units of the service that are not
        returned here are kept disabled at boot.

        `config_db` is the path of a database to evaluate instead of the live configuration
        (e.g. an uploaded one that will be used after the next reboot).
        """
        return []


class IdentifiableServiceInterface:
    async def identify(self, procname):
        raise NotImplementedError
