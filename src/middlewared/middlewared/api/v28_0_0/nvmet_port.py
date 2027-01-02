from abc import ABC
from typing import Annotated, Literal, TypeAlias

from middlewared.api.base import (
    Field,
    IPvAnyAddress,
    NonEmptyString,
    model,
)

__all__ = [
    "NVMetPortEntry",
    "NVMetPortCreateArgs",
    "NVMetPortCreateResult",
    "NVMetPortUpdateArgs",
    "NVMetPortUpdateResult",
    "NVMetPortDeleteArgs",
    "NVMetPortDeleteResult",
    "NVMetPortTransportAddressChoicesArgs",
    "NVMetPortTransportAddressChoicesResult",
]


FabricTransportType: TypeAlias = Literal["TCP", "RDMA", "FC"]
AddressFamily: TypeAlias = Literal["IPV4", "IPV6", "FC"]


@model
class NVMetPortEntry:
    id: int = Field(description="Unique identifier for the NVMe-oF port.")
    index: int = Field(description="Index of the port, for internal use.")
    addr_trtype: FabricTransportType = Field(description="Fabric transport technology name.")
    addr_trsvcid: int | NonEmptyString | None = Field(
        description=(
            "Transport-specific TRSVCID field.  When configured for TCP/IP or RDMA this will be the port number."
        ),
    )
    addr_traddr: str = Field(
        description=(
            "A transport-specific field identifying the NVMe host port to use for the connection to the controller.\n"
            "\n"
            "For TCP or RDMA transports, this will be an IPv4 or IPv6 address."
        ),
    )
    addr_adrfam: AddressFamily = Field(description="Address family.")
    inline_data_size: int | None = Field(
        default=None,
        description="Maximum size for inline data transfers or `null` for default.",
    )
    max_queue_size: int | None = Field(
        default=None,
        description="Maximum number of queue entries or `null` for default.",
    )
    pi_enable: bool | None = Field(
        default=None,
        description="Whether Protection Information (PI) is enabled or `null` for default.",
    )
    # Not supported at this time
    # addr_tsas: str | None = None
    # """ Transport Specific Address Subtype. """
    # addr_treq: Literal['Not specified', 'Required', 'Not Required'] = 'Not specified'
    # """ Transport Requirements codes for Discovery Log Page entry TREQ field. """
    enabled: bool = Field(
        default=True,
        description="Port enabled.  When NVMe target is running, cannot make changes to an enabled port.",
    )


@model(omit=("id", "index", "addr_adrfam"))
class NVMetPortCreateTemplate(NVMetPortEntry, ABC):
    pass


def validate_addr_traddr(value: str) -> str:
    if not value:
        raise ValueError("addr_traddr is required")
    return value


@model
class NVMetPortCreateRDMATCP(NVMetPortCreateTemplate):
    addr_trtype: Literal["TCP", "RDMA"]
    addr_trsvcid: int = Field(ge=1024, le=65535, default=4420)
    addr_traddr: Annotated[IPvAnyAddress, validate_addr_traddr]


@model(omit=("addr_trsvcid",))
class NVMetPortCreateFC(NVMetPortCreateTemplate):
    addr_trtype: Literal["FC"] = Field(description="Fabric transport technology name.")
    addr_traddr: NonEmptyString = Field(
        description=(
            "A transport-specific field identifying the NVMe host port to use for the connection to the controller."
        ),
    )


@model
class NVMetPortCreateArgs:
    nvmet_port_create: NVMetPortCreateRDMATCP | NVMetPortCreateFC = Field(
        discriminator="addr_trtype",
        description="NVMe-oF port configuration data for creation (TCP/RDMA or Fibre Channel).",
    )


@model
class NVMetPortCreateResult:
    result: NVMetPortEntry = Field(description="The created NVMe-oF port configuration.")


@model(update=True)
class NVMetPortUpdateRDMATCP(NVMetPortCreateRDMATCP):
    pass


@model(update=True)
class NVMetPortUpdateFC(NVMetPortCreateFC):
    pass


@model
class NVMetPortUpdateArgs:
    id: int = Field(description="ID of the NVMe-oF port to update.")
    nvmet_port_update: NVMetPortUpdateRDMATCP | NVMetPortUpdateFC = Field(
        description="Updated NVMe-oF port configuration data.",
    )


@model
class NVMetPortUpdateResult:
    result: NVMetPortEntry = Field(description="The updated NVMe-oF port configuration.")


@model
class NVMetPortDeleteOptions:
    force: bool = Field(
        default=False,
        description=(
            "Optional `boolean` to force port deletion, even if currently associated with one or more subsystems."
        ),
    )


@model
class NVMetPortDeleteArgs:
    id: int = Field(description="ID of the NVMe-oF port to delete.")
    options: NVMetPortDeleteOptions = Field(
        default_factory=NVMetPortDeleteOptions,
        description="Options controlling port deletion behavior.",
    )


@model
class NVMetPortDeleteResult:
    result: Literal[True] = Field(description="Returns `true` when the NVMe-oF port is successfully deleted.")


@model
class NVMetPortTransportAddressChoicesArgs:
    addr_trtype: FabricTransportType = Field(description="Fabric transport technology name.")
    force_ana: bool = Field(default=False, description="Return information as if ANA was enabled.")


@model
class NVMetPortTransportAddressChoicesResult:
    result: dict[str, str] = Field(description="Object mapping transport addresses to their descriptions.")
