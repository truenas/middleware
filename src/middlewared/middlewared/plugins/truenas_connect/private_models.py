from middlewared.api.base import HttpsOnlyURL, model
from middlewared.api.current import TrueNASConnectEntry


@model(update=True)
class TrueNASConnectUpdateEnvironment:
    account_service_base_url: HttpsOnlyURL
    leca_service_base_url: HttpsOnlyURL
    tnc_base_url: HttpsOnlyURL
    heartbeat_url: HttpsOnlyURL
    api_base_url: HttpsOnlyURL
    allowed_origins: list[str]


@model
class TrueNASConnectUpdateEnvironmentArgs:
    tn_connect_update_environment: TrueNASConnectUpdateEnvironment


@model
class TrueNASConnectUpdateEnvironmentResult:
    result: TrueNASConnectEntry
