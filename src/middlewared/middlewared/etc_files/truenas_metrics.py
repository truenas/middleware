from __future__ import annotations

from typing import TYPE_CHECKING

from truenas_pymetrics.config import Config, dump_config

from middlewared.plugins.etc import FileShouldNotExist
from middlewared.plugins.interface.internal_ifaces import bmc_shared_interfaces

if TYPE_CHECKING:
    from middlewared.main import Middleware
    from middlewared.plugins.etc import EtcService


def render(service: EtcService, middleware: Middleware) -> str:
    try:
        node = middleware.call_sync("failover.node")
        # interface.internal_interfaces also has the RDMA ports to ES24N shelves, and their traffic must be recorded
        ignored = (
            *middleware.call_sync("failover.internal_interface.detect"),
            *bmc_shared_interfaces(middleware.call_sync2(middleware.services.truenas.get_chassis_hardware)),
        )
        limits = middleware.call_sync2(middleware.services.metrics.config)
        return dump_config(
            Config(
                controller="" if node == "MANUAL" else node,
                ignore_interfaces=ignored,
                keep_fine_days=limits.keep_fine_days,
                keep_5m_days=limits.keep_5m_days,
                keep_1h_days=limits.keep_1h_days,
            )
        )
    except Exception:
        # After an error, etc.generate keeps the old file. The one of a controller that was not active for a while can
        # have lower limits, and the daemon would delete history. Without a file, the daemon does not start.
        middleware.logger.error("Failed to generate the configuration of truenas_metrics", exc_info=True)
        raise FileShouldNotExist()
