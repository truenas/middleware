import json
import os

from middlewared.service import Service

PATH = "/data/post-install.json"


class PostInstallService(Service):
    class Config:
        private = True

    def process(self):
        if os.path.exists(PATH):
            try:
                with open(PATH) as f:
                    data = json.load(f)

                self.process_data(data)
            finally:
                os.unlink(PATH)

    def process_data(self, data):
        self.middleware.call_sync2(self.middleware.services.tn_connect.post_install_process, data)
        for interface in data.get("network_interfaces", []):
            try:
                self.middleware.call_sync(
                    "interface.update",
                    interface["name"],
                    {
                        "aliases": interface.get("aliases", []),
                        "ipv4_dhcp": interface.get("ipv4_dhcp", False),
                        "ipv6_auto": interface.get("ipv6_auto", False),
                    },
                )
            except Exception as e:
                self.logger.warning("Error configuring interface %r from post_install: %r", interface["name"], e)

        self.middleware.call_sync("interface.checkin")


async def setup(middleware):
    try:
        await middleware.call("postinstall.process")
    except Exception:
        middleware.logger.error("Error processing post_install file", exc_info=True)
