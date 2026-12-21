from __future__ import annotations

from typing import TYPE_CHECKING

from middlewared.api import api_method
from middlewared.api.current import (
    NetworkConfigurationActivityChoicesArgs,
    NetworkConfigurationActivityChoicesResult,
    NetworkConfigurationEntry,
    NetworkConfigurationUpdate,
    NetworkConfigurationUpdateArgs,
    NetworkConfigurationUpdateResult,
)
from middlewared.service import GenericConfigService, private

from .config import NetworkConfigurationConfigServicePart

if TYPE_CHECKING:
    from middlewared.main import Middleware

__all__ = ("NetworkConfigurationService",)


class NetworkConfigurationService(GenericConfigService[NetworkConfigurationEntry]):
    class Config:
        namespace = "network.configuration"
        cli_namespace = "network.configuration"
        role_prefix = "NETWORK_GENERAL"
        entry = NetworkConfigurationEntry
        generic = True

    def __init__(self, middleware: Middleware) -> None:
        super().__init__(middleware)
        self._svc_part = NetworkConfigurationConfigServicePart(self.context)

    @api_method(
        NetworkConfigurationUpdateArgs,
        NetworkConfigurationUpdateResult,
        audit="Update network global configuration",
        check_annotations=True,
    )
    async def do_update(self, data: NetworkConfigurationUpdate) -> NetworkConfigurationEntry:
        """
        Update Network Configuration Service configuration.
        """
        return await self._svc_part.do_update(data)

    @api_method(
        NetworkConfigurationActivityChoicesArgs,
        NetworkConfigurationActivityChoicesResult,
        roles=["NETWORK_GENERAL_READ"],
        check_annotations=True,
    )
    async def activity_choices(self) -> list[list[str]]:
        """
        Returns allowed/forbidden network activity choices.
        """
        choices: list[list[str]] = await self.middleware.call("network.general.activity_choices")
        return choices

    @private
    async def toggle_announcement(self) -> None:
        await (await self.call2(self.s.service.control, "RESTART", "discovery")).wait(raise_error=True)
