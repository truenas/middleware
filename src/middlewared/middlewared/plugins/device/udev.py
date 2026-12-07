from __future__ import annotations

import subprocess
import time
from typing import TYPE_CHECKING

import pyudev

from middlewared.utils import run
from middlewared.utils.threading import start_daemon_thread

if TYPE_CHECKING:
    from middlewared.main import Middleware
    from middlewared.service import ServiceContext


async def settle_udev_events(context: ServiceContext) -> None:
    cp = await run(["udevadm", "settle"], stdout=subprocess.DEVNULL, check=False)
    if cp.returncode != 0:
        context.logger.error("Failed to settle udev events: %s", cp.stderr.decode())


async def trigger_udev_events(context: ServiceContext, device: str) -> None:
    cp = await run(["udevadm", "trigger", device], stdout=subprocess.DEVNULL, check=False)
    if cp.returncode != 0:
        context.logger.error("Failed to trigger udev events: %s", cp.stderr.decode())


def udev_events(middleware: Middleware) -> None:
    while True:
        # We always want to keep polling udev, let's log what error we are
        # seeing and fix them as we come across them
        try:
            context = pyudev.Context()
            monitor = pyudev.Monitor.from_netlink(context)
            # 256 MiB handles systems with hundreds of disks
            monitor.set_receive_buffer_size(268435456)
            monitor.filter_by(subsystem="block")
            monitor.filter_by(subsystem="dlm")
            monitor.filter_by(subsystem="net")
            for device in iter(monitor.poll, None):
                data = dict(device) | {"SYS_NAME": device.sys_name}
                if device.subsystem == "net":
                    # udev.net hook is inline=True
                    middleware.call_hook_inline(f"udev.{device.subsystem}", data=data)
                else:
                    middleware.call_hook_sync(f"udev.{device.subsystem}", data=data)
        except Exception:
            middleware.logger.error("Polling udev failed", exc_info=True)
            time.sleep(10)


def setup(middleware: Middleware) -> None:
    start_daemon_thread(name="udev_events", target=udev_events, args=(middleware,))
