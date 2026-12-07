from collections.abc import Generator, Iterable
import contextlib
import os
from pathlib import PurePath
from typing import Any

from middlewared.api.current import AppEntry
from middlewared.plugins.docker.state_utils import IX_APPS_MOUNT_PATH

from .lifecycle import get_rendered_template_config_of_app


def compose_bind_sources(compose_config: dict[str, Any]) -> Generator[str]:
    """Yield the host paths that the compose file bind-mounts."""
    for service in (compose_config.get("services") or {}).values():
        for volume in service.get("volumes") or []:
            if isinstance(volume, dict):
                source = str(volume.get("source") or "")
            elif ":" in volume:
                source = volume.split(":", 1)[0]
            else:
                continue
            if source.startswith("/"):
                yield source
    for volume in (compose_config.get("volumes") or {}).values():
        driver_opts = (volume or {}).get("driver_opts") or {}
        device = str(driver_opts.get("device") or "")
        if "bind" in str(driver_opts.get("o") or "").split(",") and device.startswith("/"):
            yield device


def get_host_paths(app: AppEntry) -> list[str]:
    """Return the bind-mount sources of the app that other services can share."""
    sources = [volume.source for volume in app.active_workloads.volumes]
    if app.version is not None:
        with contextlib.suppress(FileNotFoundError):
            sources.extend(compose_bind_sources(get_rendered_template_config_of_app(app.name, app.version)))
    return shared_host_paths(sources)


def shared_host_paths(sources: Iterable[str]) -> list[str]:
    """Return the sources under or above `/mnt`, without duplicates and without the apps dataset."""
    pools = PurePath("/mnt")
    host_paths: dict[str, None] = {}
    for source in sources:
        path = PurePath(os.path.normpath(source))
        # Skips the app's own storage under the apps dataset
        if path.is_relative_to(IX_APPS_MOUNT_PATH):
            continue
        # `/`, `/mnt` and `/mnt/tank` are included
        if path.is_relative_to(pools) or pools.is_relative_to(path):
            host_paths[source] = None
    return list(host_paths)
