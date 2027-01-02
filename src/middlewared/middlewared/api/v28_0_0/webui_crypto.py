from middlewared.api.base import Field, model

__all__ = (
    "WebUICryptoGetCertificateDomainNamesArgs",
    "WebUICryptoGetCertificateDomainNamesResult",
)


@model
class WebUICryptoGetCertificateDomainNamesArgs:
    cert_id: int = Field(description="ID of the certificate to extract domain names from.")


@model
class WebUICryptoGetCertificateDomainNamesResult:
    result: list = Field(description="Array of domain names found in the certificate (CN and SAN entries).")
