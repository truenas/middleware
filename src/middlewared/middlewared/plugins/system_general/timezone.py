from __future__ import annotations

from functools import cache
import os
from typing import TYPE_CHECKING

from middlewared.api.current import ServiceOptions
from middlewared.utils import run

if TYPE_CHECKING:
    from middlewared.service import ServiceContext

ZONEINFO_DIR = "/usr/share/zoneinfo"
FALLBACK_TZ = "UTC"


@cache
def _available_zones() -> frozenset[str]:
    # Walk /usr/share/zoneinfo once and collect every name that resolves to a
    # real file (regular file or non-dangling symlink). Building a set up-front
    # lets the validator and dropdown do O(1) membership checks against ~600
    # candidates from tzdata.zi instead of one stat() per candidate.
    found: set[str] = set()
    pending: list[str] = [""]
    while pending:
        rel = pending.pop()
        path = os.path.join(ZONEINFO_DIR, rel) if rel else ZONEINFO_DIR
        with os.scandir(path) as it:
            for entry in it:
                name = f"{rel}/{entry.name}" if rel else entry.name
                if entry.is_dir(follow_symlinks=False):
                    pending.append(name)
                elif entry.is_file(follow_symlinks=True):
                    # is_file(follow_symlinks=True) is False for dangling
                    # symlinks because the underlying stat() fails -- exactly
                    # the filter we want.
                    found.add(name)
    return frozenset(found)


def timezone_is_available(name: str) -> bool:
    return bool(name) and name in _available_zones()


@cache
def tz_choices() -> tuple[tuple[str, str], ...]:
    # Logic deduced from what timedatectl list-timezones does, with an
    # additional on-disk existence check: tzdata.zi declares all historical
    # aliases (e.g. "Japan", "GB", "Hongkong"), but on Debian trixie we
    # don't have those in by default. Keep
    # only entries whose zone file actually resolves so we never offer the user
    # a name that would produce a dangling /etc/localtime.
    available = _available_zones()
    tz: list[tuple[str, str]] = []
    with open(os.path.join(ZONEINFO_DIR, "tzdata.zi")) as f:
        for line in filter(lambda x: x and x[0] in ("Z", "L"), f):
            index = 1 if line[0] == "Z" else 2
            name = line.split()[index].strip()
            if name in available:
                tz.append((name, name))
    return tuple(tz)


async def effective_timezone(context: ServiceContext) -> str:
    """Returns the configured timezone, or the fallback when the configured name is not installed.
    It reads the datastore directly, so it works before the service is fully set up.
    """
    # A stale DB value left over from an upgrade (for example "Japan") must not crash the consumers.
    # The localtime etc renderer raises the user-visible alert exactly once.
    settings = await context.middleware.call("datastore.config", "system.settings", {"prefix": "stg_"})
    name: str = settings["timezone"]
    if timezone_is_available(name):
        return name
    return FALLBACK_TZ


async def apply_timezone_to_running_system(context: ServiceContext) -> None:
    # The interactive update path, failover.call_remote from the active node, and vrrp_master on
    # become-master all call this. A newly promoted node then converges to the timezone in the DB without
    # a reboot.
    tz = await effective_timezone(context)
    await (
        await context.call2(context.s.service.control, "RELOAD", "timeservices", ServiceOptions(ha_propagate=False))
    ).wait(raise_error=True)
    # Restart cron so it inherits the new TZ env from middlewared.
    await (await context.call2(context.s.service.control, "RESTART", "cron", ServiceOptions(ha_propagate=False))).wait(
        raise_error=True
    )
    # Update systemd-timedated's cache so `timedatectl status` and journald
    # (which subscribes to timedated's PropertiesChanged signal) reflect the
    # change without a reboot. We do not do this from ix-etc because at boot
    # ix-etc.service runs Before sysinit.target while systemd-timedated is
    # ordered After it, so a D-Bus call from there would deadlock. This
    # function only runs from contexts that come after sysinit.target.
    cp = await run(["timedatectl", "set-timezone", tz], check=False, encoding="utf-8")
    if cp.returncode:
        context.logger.warning("timedatectl set-timezone %r failed: %s", tz, cp.stderr)
