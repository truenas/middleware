from __future__ import annotations

import json
import os
from typing import TYPE_CHECKING, Any

from middlewared.api.current import InterfaceUpdate
from middlewared.service import Service

if TYPE_CHECKING:
    from middlewared.main import Middleware

__all__ = ("PostInstallService",)

PATH = "/data/post-install.json"


class PostInstallService(Service):
    class Config:
        private = True

    def process(self) -> None:
        if os.path.exists(PATH):
            try:
                with open(PATH) as f:
                    data = json.load(f)

                self.process_data(data)
            finally:
                os.unlink(PATH)

    def process_data(self, data: dict[str, Any]) -> None:
        self.call_sync2(self.s.tn_connect.post_install_process, data)
        for interface in data.get("network_interfaces", []):
            try:
                self.call_sync2(
                    self.s.interface.update,
                    interface["name"],
                    InterfaceUpdate(
                        aliases=interface.get("aliases", []),
                        ipv4_dhcp=interface.get("ipv4_dhcp", False),
                        ipv6_auto=interface.get("ipv6_auto", False),
                    ),
                )
            except Exception as e:
                self.logger.warning("Error configuring interface %r from post_install: %r", interface["name"], e)

        self.call_sync2(self.s.interface.checkin)


async def setup(middleware: Middleware) -> None:
    try:
        await middleware.call2(middleware.services.postinstall.process)
    except Exception:
        middleware.logger.error("Error processing post_install file", exc_info=True)
