from middlewared.api.base import (
    Field,
    IPv4Network,
    IPv6Network,
    model,
)

__all__ = [
    "LXCConfigEntry",
    "LXCConfigUpdate",
    "LXCConfigUpdateArgs",
    "LXCConfigUpdateResult",
    "LXCConfigBridgeChoicesArgs",
    "LXCConfigBridgeChoicesResult",
]


@model
class LXCConfigEntry:
    id: int = Field(description="Configuration ID.")
    preferred_pool: str | None = Field(default=None, description="Default pool used by containers and image datasets.")
    bridge: str | None = Field(
        default=None,
        description=(
            "Bridge that new container NICs attach to by default. `null` selects the automatically managed "
            "`truenasbr0` bridge, which provides DHCP, DNS and NAT for containers. Changing it does not move existing "
            "NICs."
        ),
    )
    v4_network: IPv4Network = Field(description="IPv4 network CIDR for the container bridge network.")
    v6_network: IPv6Network = Field(description="IPv6 network CIDR for the container bridge network.")


@model(update=True, omit=("id",))
class LXCConfigUpdate(LXCConfigEntry):
    pass


@model
class LXCConfigUpdateArgs:
    data: LXCConfigUpdate = Field(description="LXC config update parameters.")


@model
class LXCConfigUpdateResult:
    result: LXCConfigEntry = Field(description="Updated LXC configuration.")


@model
class LXCConfigBridgeChoicesArgs:
    pass


@model
class LXCConfigBridgeChoicesResult:
    result: dict[str, str] = Field(
        description="Object of available network bridge interfaces and their configurations.",
    )
