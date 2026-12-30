from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING

from truenas_pymetrics.collectors import COLLECTORS, CollectorSpec

from middlewared.plugins.interface.internal_ifaces import bmc_shared_interfaces
from middlewared.service import ValidationErrors

if TYPE_CHECKING:
    from middlewared.api.current import UPSEntry
    from middlewared.main import Middleware

__all__ = ("find_collector", "ignored_interfaces", "ups_server")


def find_collector(
    verrors: ValidationErrors, schema: str, name: str, fields: Iterable[str], *, peaks: bool
) -> CollectorSpec | None:
    """Return the collector with this name. An unknown collector or field is added to the errors."""
    collector = next((spec for spec in COLLECTORS if spec.name == name), None)
    if collector is None:
        verrors.add(f"{schema}collector", f"{name} is not a collector")
        return None
    known = {field.name for field in collector.fields}
    if peaks:
        known |= {peak.name for peak in collector.peaks}
    if unknown := sorted(set(fields) - known):
        verrors.add(f"{schema}fields", f"{name} has no field {', '.join(unknown)}")
    return collector


def ignored_interfaces(middleware: Middleware) -> tuple[str, ...]:
    """Return the interfaces that belong to TrueNAS and not to the user."""
    # interface.internal_interfaces also has the RDMA ports to ES24N shelves, and their traffic must be recorded
    return (
        *middleware.call_sync("failover.internal_interface.detect"),
        *bmc_shared_interfaces(middleware.call_sync2(middleware.services.truenas.get_chassis_hardware)),
    )


def ups_server(config: UPSEntry) -> tuple[str, int, str]:
    """Return the host and the port of the server of the UPS, and the name of the UPS.

    The host is empty when no UPS was ever configured."""
    if config.mode == "MASTER":
        host = "localhost" if config.driver else ""
    else:
        host = config.remotehost
    return host, config.remoteport, config.identifier
