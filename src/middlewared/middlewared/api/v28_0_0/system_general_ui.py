from middlewared.api.base import Field, NonNegativeInt, model

__all__ = [
    "SystemGeneralUiAddressChoicesArgs",
    "SystemGeneralUiAddressChoicesResult",
    "SystemGeneralUiCertificateChoicesArgs",
    "SystemGeneralUiCertificateChoicesResult",
    "SystemGeneralUiHttpsprotocolsChoicesArgs",
    "SystemGeneralUiHttpsprotocolsChoicesResult",
    "SystemGeneralLocalUrlArgs",
    "SystemGeneralLocalUrlResult",
    "SystemGeneralUiRestartArgs",
    "SystemGeneralUiRestartResult",
    "SystemGeneralUiV6addressChoicesArgs",
    "SystemGeneralUiV6addressChoicesResult",
]


@model
class SystemGeneralUiAddressChoicesArgs:
    pass


@model
class SystemGeneralUiAddressChoicesResult:
    result: dict[str, str] = Field(
        description="Object of available IPv4 addresses and their interface names for UI binding.",
    )


@model
class SystemGeneralUiCertificateChoicesArgs:
    pass


@model
class SystemGeneralUiCertificateChoicesResult:
    result: dict[int, str] = Field(description="Object of available certificate IDs and their names for UI HTTPS.")


@model
class SystemGeneralUiHttpsprotocolsChoicesArgs:
    pass


@model
class SystemGeneralUiHttpsprotocolsChoicesResult:
    result: dict[str, str] = Field(description="Object of available HTTPS protocol versions and their descriptions.")


@model
class SystemGeneralLocalUrlArgs:
    pass


@model
class SystemGeneralLocalUrlResult:
    result: str = Field(description="The local URL for accessing the web UI.")


@model
class SystemGeneralUiRestartArgs:
    delay: NonNegativeInt = Field(default=3, description="How long to wait before the UI is restarted.")


@model
class SystemGeneralUiRestartResult:
    result: None = Field(description="Returns `null` on successful UI restart initiation.")


@model
class SystemGeneralUiV6addressChoicesArgs:
    pass


@model
class SystemGeneralUiV6addressChoicesResult:
    result: dict[str, str] = Field(
        description="Object of available IPv6 addresses and their interface names for UI binding.",
    )
