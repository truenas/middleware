from dataclasses import dataclass
import datetime

from middlewared.api.current import PoolResilverEntry
from middlewared.service import ServiceContext


@dataclass(frozen=True)
class ResilverPriority:
    """ZFS tunables written to sysfs to control resilver/scrub aggressiveness."""

    resilver_min_time_ms: int
    nia_credit: int
    nia_delay: int
    scrub_max_active: int


# Applied while inside the user-configured off-peak window (resilver favored).
HIGH_PRIORITY = ResilverPriority(resilver_min_time_ms=3000, nia_credit=10, nia_delay=2, scrub_max_active=8)
# Applied outside the off-peak window (production I/O favored).
LOW_PRIORITY = ResilverPriority(resilver_min_time_ms=1500, nia_credit=5, nia_delay=5, scrub_max_active=3)


def calculate_resilver_priority(resilver: PoolResilverEntry, now: datetime.datetime | None = None) -> ResilverPriority:
    """
    Determine the ZFS resilver tunables for a resilver configuration.

    Returns ``HIGH_PRIORITY`` when ``now`` falls inside the configured off-peak
    window (`begin`/`end`/`weekday`), otherwise ``LOW_PRIORITY``. ``now`` defaults
    to the current local time and exists primarily so the decision is testable.

    If `begin` > `end` the window rolls over midnight into the following morning.
    """
    if now is None:
        now = datetime.datetime.now()

    begin = datetime.time.fromisoformat(resilver.begin)
    end = datetime.time.fromisoformat(resilver.end)
    higher_prio = False
    now_t = now.time()
    # end overlaps the day
    if begin > end:
        if now.isoweekday() in resilver.weekday and now_t >= begin:
            higher_prio = True
        else:
            lastweekday = now.isoweekday() - 1
            if lastweekday == 0:
                lastweekday = 7
            if lastweekday in resilver.weekday and now_t < end:
                higher_prio = True
    # end does not overlap the day
    else:
        if now.isoweekday() in resilver.weekday and now_t >= begin and now_t < end:
            higher_prio = True

    if higher_prio:
        return HIGH_PRIORITY

    return LOW_PRIORITY


def configure_priority(context: ServiceContext) -> None:
    resilver = context.call_sync2(context.s.pool.resilver.config)
    if not resilver.enabled or not resilver.weekday:
        return

    priority = calculate_resilver_priority(resilver)

    with open("/sys/module/zfs/parameters/zfs_resilver_min_time_ms", "w") as f:
        f.write(str(priority.resilver_min_time_ms))
    with open("/sys/module/zfs/parameters/zfs_vdev_nia_credit", "w") as f:
        f.write(str(priority.nia_credit))
    with open("/sys/module/zfs/parameters/zfs_vdev_nia_delay", "w") as f:
        f.write(str(priority.nia_delay))
    with open("/sys/module/zfs/parameters/zfs_vdev_scrub_max_active", "w") as f:
        f.write(str(priority.scrub_max_active))
