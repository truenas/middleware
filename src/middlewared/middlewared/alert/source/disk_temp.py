# Copyright (c) - iXsystems Inc. dba TrueNAS
#
# Licensed under the terms of the TrueNAS Enterprise License Agreement
# See the file LICENSE.IX for complete terms and conditions

from dataclasses import dataclass
from typing import Any

from middlewared.alert.base import (
    Alert,
    AlertCategory,
    AlertClass,
    AlertClassConfig,
    AlertLevel,
    AlertSource,
)
from middlewared.alert.shared_context import SharedContext


@dataclass(kw_only=True)
class DiskTemperatureTooHotAlert(AlertClass):
    config = AlertClassConfig(
        category=AlertCategory.HARDWARE,
        level=AlertLevel.CRITICAL,
        title="Disk Temperature Is Too Hot",
        text=(
            "Disk %(device)s (with serial: %(serial)s) critical temperature"
            " threshold is %(crit_threshold)d degrees celsius and the"
            " current temp is %(temp)d degrees celsius"
        ),
    )

    device: str
    serial: str
    crit_threshold: int
    temp: int


class DiskTemperatureTooHotAlertSource(AlertSource):
    run_on_backup_node = False

    async def check(self, shared_context: SharedContext) -> list[Alert[Any]] | Alert[Any] | None:
        alerts: list[Alert[Any]] = list()
        disk_map = {i.name: i for i in await self.call2(self.s.disk.get_disks)}
        temp_cache = await self.call2(self.s.disk.temperatures, [], True)
        for disk, (temp, crit) in temp_cache.items():
            if temp is None or crit is None or crit <= 0:
                continue
            elif temp < crit:
                continue

            try:
                di = disk_map[disk]
            except KeyError:
                # We're checking a cache of disk temps
                # so disk could have gone away by the time
                # this alert runs
                continue
            else:
                alerts.append(
                    Alert(
                        DiskTemperatureTooHotAlert(
                            device=f"/dev/{disk}",
                            serial=di.serial or "<unknown>",
                            crit_threshold=crit,
                            temp=temp,
                        )
                    )
                )
        return alerts
