from typing import Literal

from middlewared.api.base import Field, model

__all__ = [
    "RdmaLinkConfig",
    "RDMAGetCardChoicesArgs",
    "RDMAGetCardChoicesResult",
    "RDMACapableProtocolsArgs",
    "RDMACapableProtocolsResult",
]


@model
class RdmaLinkConfig:
    rdma: str = Field(description="Name of the RDMA device.")
    netdev: str = Field(description="Name of the corresponding network device.")


@model
class RDMAGetCardChoicesArgs:
    pass


@model
class RdmaCardConfig:
    name: str = Field(description="Name of the RDMA card.")
    serial: str = Field(description="Serial number of the RDMA card.")
    product: str = Field(description="Product name of the RDMA card.")
    part_number: str = Field(description="Part number of the RDMA card.")
    links: list[RdmaLinkConfig] = Field(description="Array of RDMA link configurations available on this card.")


@model
class RDMAGetCardChoicesResult:
    result: list[RdmaCardConfig] = Field(description="Array of RDMA cards available on the system.")


@model
class RDMACapableProtocolsArgs:
    pass


@model
class RDMACapableProtocolsResult:
    result: list[Literal["ISER", "NFS", "NVMET"]] = Field(
        description="Array of protocols that support RDMA acceleration.",
    )
