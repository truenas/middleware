from __future__ import annotations

import threading
import time
from typing import TYPE_CHECKING

from truenas_pymetrics.disks import DiskKeys

if TYPE_CHECKING:
    from middlewared.main import Middleware

__all__ = ("EntityNames", "container_names")

# How often the identities of the disks are read, in seconds. The daemon also commits a new disk only once a minute.
DISK_REFRESH = 60.0
# How long to wait for the identities of disks without a unique serial, in seconds
DISK_WAIT = 1.0


def container_names(middleware: Middleware) -> dict[str, str]:
    """Return the name of each container by its UUID, also of the ones that do not run."""
    return {row["uuid"]: row["name"] for row in middleware.call_sync("datastore.query", "container.container")}


class EntityNames:
    """The current names of disks and containers by the keys of their history.

    The names in the database are the ones of the last sample. After a boot, another disk can have such a name. The
    daemon knows only the UUIDs of the containers."""

    def __init__(self, middleware: Middleware) -> None:
        self.middleware = middleware
        self.lock = threading.Lock()
        self.disks = DiskKeys()
        self.refresh_at = 0.0

    def current(self, collector: str) -> dict[str, str] | None:
        """Return the names of the entities of a collector, or None when the ones in the database are right."""
        if collector in ("disk", "disk_temperature"):
            return self.disk_names()
        if collector == "container":
            return container_names(self.middleware)
        return None

    def disk_names(self) -> dict[str, str]:
        with self.lock:
            if time.monotonic() >= self.refresh_at:
                self.disks.refresh()
                self.disks.wait(DISK_WAIT)
                self.refresh_at = time.monotonic() + DISK_REFRESH
            return {key: name for name, key in self.disks.current().items()}
