from middlewared.api.base import Field, IPvAnyAddress, NotRequired, model

__all__ = [
    "NetworkGeneralSummary",
    "NetworkGeneralSummaryArgs",
    "NetworkGeneralSummaryIP",
    "NetworkGeneralSummaryResult",
]


@model
class NetworkGeneralSummaryIP:
    IPV4: list[str] = Field(default=NotRequired, description="Array of IPv4 addresses assigned to this interface.")
    IPV6: list[str] = Field(default=NotRequired, description="Array of IPv6 addresses assigned to this interface.")


@model
class NetworkGeneralSummaryArgs:
    pass


@model
class NetworkGeneralSummary:
    ips: dict[str, NetworkGeneralSummaryIP] = Field(
        description="Object mapping interface names to their IP address information.",
    )
    default_routes: list[IPvAnyAddress] = Field(description="Array of default gateway addresses.")
    nameservers: list[IPvAnyAddress] = Field(description="Array of configured DNS server addresses.")


@model
class NetworkGeneralSummaryResult:
    result: NetworkGeneralSummary
