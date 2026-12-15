from .base import SimpleService


class DiscoveryService(SimpleService):
    name = "discovery"
    reloadable = True
    may_run_on_standby = False

    etc = ["discovery"]

    systemd_unit = "truenas-discoveryd"

    async def reload(self) -> None:
        announce = (await self.call2(self.s.network.configuration.config)).service_announcement
        if not any((announce.mdns, announce.netbios, announce.wsd)):
            return

        state = await self.get_state()
        cmd = "reload" if state.running else "start"
        await self._systemd_unit("truenas-discoveryd", cmd)
