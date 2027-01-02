from middlewared.api.base import Field, model

__all__ = (
    "CertificateCountryChoicesArgs",
    "CertificateCountryChoicesResult",
    "CertificateAcmeServerChoicesArgs",
    "CertificateAcmeServerChoicesResult",
    "CertificateEcCurveChoicesArgs",
    "CertificateEcCurveChoicesResult",
    "CertificateExtendedKeyUsageChoicesArgs",
    "CertificateExtendedKeyUsageChoicesResult",
)


@model
class CertificateCountryChoicesArgs:
    pass


@model
class CertificateCountryChoicesResult:
    result: dict[str, str] = Field(
        description="Object mapping country codes to country names for certificate creation.",
    )


@model
class CertificateAcmeServerChoicesArgs:
    pass


@model
class CertificateAcmeServerChoicesResult:
    result: dict[str, str] = Field(description="Object mapping ACME server identifiers to their directory URLs.")


@model
class CertificateEcCurveChoicesArgs:
    pass


@model
class CertificateEcCurveChoicesResult:
    result: dict[str, str] = Field(description="Object mapping elliptic curve identifiers.")


@model
class CertificateExtendedKeyUsageChoicesArgs:
    pass


@model
class CertificateExtendedKeyUsageChoicesResult:
    result: dict[str, str] = Field(description="Object mapping extended key usage OIDs.")
