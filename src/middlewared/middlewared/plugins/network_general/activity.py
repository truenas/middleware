from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from middlewared.service import ServiceContext


class NetworkActivityRegistry:
    def __init__(self, context: ServiceContext) -> None:
        self.context = context
        self.activities: dict[str, str] = {}

    def register(self, name: str, description: str) -> None:
        if name in self.activities:
            raise RuntimeError(f"Network activity {name} is already registered")

        self.activities[name] = description

    def choices(self) -> list[list[str]]:
        return sorted([[k, v] for k, v in self.activities.items()], key=lambda t: t[1].lower())

    async def can_perform(self, name: str) -> bool:
        if name not in self.activities:
            raise RuntimeError(f"Unknown network activity {name}")

        config = await self.context.call2(self.context.s.network.configuration.config)
        if config.activity.type == "ALLOW":
            return name in config.activity.activities
        else:
            return name not in config.activity.activities
