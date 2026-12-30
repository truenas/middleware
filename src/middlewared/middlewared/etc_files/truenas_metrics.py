from __future__ import annotations

from typing import TYPE_CHECKING

from truenas_pymetrics.config import Config, dump_config

from middlewared.plugins.etc import FileShouldNotExist
from middlewared.plugins.metrics.collectors import ignored_interfaces, ups_server
from middlewared.plugins.metrics.exporters import exporter_config

if TYPE_CHECKING:
    from middlewared.main import Middleware
    from middlewared.plugins.etc import EtcService


def render(service: EtcService, middleware: Middleware) -> str:
    try:
        node = middleware.call_sync("failover.node")
        limits = middleware.call_sync2(middleware.services.metrics.config)
        ups_host, ups_port, ups_identifier = ups_server(middleware.call_sync2(middleware.services.ups.config))
        exporters = middleware.call_sync2(middleware.services.metrics.exporters.query, [["enabled", "=", True]])
        return dump_config(
            Config(
                controller="" if node == "MANUAL" else node,
                ignore_interfaces=ignored_interfaces(middleware),
                keep_fine_days=limits.keep_fine_days,
                keep_5m_days=limits.keep_5m_days,
                keep_1h_days=limits.keep_1h_days,
                ups_host=ups_host,
                ups_port=ups_port,
                ups_identifier=ups_identifier,
                exporters=tuple(exporter_config(exporter) for exporter in exporters),
            )
        )
    except Exception:
        # After an error, etc.generate keeps the old file. The one of a controller that was not active for a while can
        # have lower limits, and the daemon would delete history. Without a file, the daemon does not start.
        middleware.logger.error("Failed to generate the configuration of truenas_metrics", exc_info=True)
        raise FileShouldNotExist()
