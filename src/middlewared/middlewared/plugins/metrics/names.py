from __future__ import annotations

from collections.abc import Callable
import threading
import time
from typing import TYPE_CHECKING

from truenas_pymetrics.disks import DiskKeys
from truenas_pymetrics.store import natural_key

if TYPE_CHECKING:
    from middlewared.main import Middleware

__all__ = ("CurrentDisks", "EntityNames", "container_names")

# How often the identities of the disks are read, in seconds. The daemon also commits a new disk only once a minute.
DISK_REFRESH = 60.0
# How long to wait for the identities of disks without a unique serial, in seconds
DISK_WAIT = 1.0


def container_names(middleware: Middleware) -> dict[str, str]:
    """Return the name of each container by its UUID, also of the ones that do not run."""
    return {row["uuid"]: row["name"] for row in middleware.call_sync("datastore.query", "container.container")}


class CurrentDisks:
    """The disks of the system by the keys of their history, with a text for each one.

    describe gets the name of a disk and returns its text. The keys and the texts are read together, because after a
    hotplug a name can belong to another disk."""

    def __init__(self, describe: Callable[[str], str] = str) -> None:
        self.describe = describe
        self.lock = threading.Lock()
        self.keys = DiskKeys()
        self.refresh_at = 0.0
        self.texts: dict[str, str] = {}

    def read(self) -> dict[str, str]:
        """Return the text of each disk by its key, in the natural order of the disk names."""
        with self.lock:
            if time.monotonic() >= self.refresh_at:
                self.keys.refresh()
                self.keys.wait(DISK_WAIT)
                current = self.keys.current()
                self.texts = {current[name]: self.describe(name) for name in sorted(current, key=natural_key)}
                self.refresh_at = time.monotonic() + DISK_REFRESH
            return self.texts


class EntityNames:
    """The current names of disks and containers by the keys of their history.

    The names in the database are the ones of the last sample. After a boot, another disk can have such a name. The
    daemon knows only the UUIDs of the containers."""

    def __init__(self, middleware: Middleware) -> None:
        self.middleware = middleware
        self.disks = CurrentDisks()

    def current(self, collector: str) -> dict[str, str] | None:
        """Return the names of the entities of a collector, or None when the ones in the database are right."""
        if collector in ("disk", "disk_temperature"):
            return self.disks.read()
        if collector == "container":
            return container_names(self.middleware)
        return None
