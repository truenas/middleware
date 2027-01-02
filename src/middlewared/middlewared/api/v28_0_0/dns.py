from middlewared.api.base import Field, IPvAnyAddress, model

__all__ = ["DNSQueryItem"]


@model
class DNSQueryItem:
    nameserver: IPvAnyAddress = Field(description="IP address of the DNS nameserver to query.")
