from __future__ import annotations

from typing import TYPE_CHECKING, Literal

from middlewared.service_exception import CallError

if TYPE_CHECKING:
    from middlewared.service import ServiceContext


def smart_test(
    context: ServiceContext, type_: Literal["LONG", "SHORT", "OFFLINE", "CONVEYANCE"], disks: list[str]
) -> None:
    # NOTE: this private endpoint exists solely for
    # a migration that we added when we removed SMART
    # from UI/MW. It's called by our cron plugin.
    test_types: dict[str, Literal["long", "short", "offline", "conveyance"]] = {
        "LONG": "long",
        "SHORT": "short",
        "OFFLINE": "offline",
        "CONVEYANCE": "conveyance",
    }
    errors = list()
    for disk in context.call_sync2(context.s.disk.get_disks):
        if "*" in disks or disk.identifier in disks:
            try:
                disk.smartctl_test(test_types[type_])
            except Exception as e:
                errors.append(str(e))
    if errors:
        raise CallError("\n\n".join(errors))
