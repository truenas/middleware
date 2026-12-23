from __future__ import annotations

from typing import TYPE_CHECKING

from middlewared.api import api_method
from middlewared.api.current import NetworkGeneralSummary, NetworkGeneralSummaryArgs, NetworkGeneralSummaryResult
from middlewared.service import NetworkActivityDisabled, Service, private

from .activity import NetworkActivityRegistry
from .summary import summary

if TYPE_CHECKING:
    from middlewared.main import Middleware

__all__ = ("NetworkGeneralService",)


class NetworkGeneralService(Service):
    class Config:
        namespace = "network.general"
        cli_namespace = "network.general"

    def __init__(self, middleware: Middleware) -> None:
        super().__init__(middleware)
        self._activities = NetworkActivityRegistry(self.context)

    @api_method(
        NetworkGeneralSummaryArgs,
        NetworkGeneralSummaryResult,
        roles=["NETWORK_GENERAL_READ"],
        check_annotations=True,
    )
    async def summary(self) -> NetworkGeneralSummary:
        """
        Retrieve general information for current Network.

        Returns a dictionary. For example::

            {
                "ips": {
                    "vtnet0": {
                        "IPV4": [
                            "192.168.0.15/24"
                        ]
                    }
                },
                "default_routes": [
                    "192.168.0.1"
                ],
                "nameservers": [
                    "192.168.0.1"
                ]
            }
        """
        return await summary(self.context)

    @private
    def register_activity(self, name: str, description: str) -> None:
        self._activities.register(name, description)

    @private
    def activity_choices(self) -> list[list[str]]:
        return self._activities.choices()

    @private
    async def can_perform_activity(self, name: str) -> bool:
        return await self._activities.can_perform(name)

    @private
    async def will_perform_activity(self, name: str) -> None:
        if not await self.call2(self.s.network.general.can_perform_activity, name):
            raise NetworkActivityDisabled(f'Network activity "{self._activities.activities[name]}" is disabled')
