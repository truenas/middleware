from typing import Literal

from middlewared.api.base import model
from middlewared.api.base.jsonschema import add_attrs, json_schema, replace_refs

from .common import AuditEvent, AuditEventVersion, convert_schema_to_set


@model
class AuditEventMiddlewareAuthenticationEventDataCredentials:
    type: str
    data: dict


@model
class AuditEventMiddlewareAuthenticationEventData:
    credentials: AuditEventMiddlewareAuthenticationEventDataCredentials | None
    error: str | None
    vers: AuditEventVersion


@model
class AuditEventMiddlewareMethodCallEventData:
    method: str
    params: list
    description: str | None
    authenticated: bool
    authorized: bool
    vers: AuditEventVersion


@model
class AuditEventMiddlewareRebootShutdownEventData:
    reason: str | None


@model
class AuditEventMiddlewareWebshellAuthenticationEventData:
    shell_type: Literal['HOST', 'VM', 'CONTAINER', 'APP']
    target: dict | None
    username: str | None
    error: str | None
    vers: AuditEventVersion


@model
class AuditEventMiddlewareWebshellLogoutEventData:
    shell_type: Literal['HOST', 'VM', 'CONTAINER', 'APP']
    target: dict | None
    username: str
    vers: AuditEventVersion


@model
class AuditEventMiddlewareServiceDataTNConnectd:
    session_id: str
    key_id: str
    path_addr: str | None


@model
class AuditEventMiddlewareServiceData:
    vers: AuditEventVersion
    origin: str | None
    protocol: Literal['REST', 'WEBSOCKET']
    credentials: dict | None
    tn_connectd: AuditEventMiddlewareServiceDataTNConnectd | None = None


@model
class AuditEventMiddleware(AuditEvent):
    event: Literal['AUTHENTICATION', 'METHOD_CALL', 'REBOOT', 'SHUTDOWN', 'WEBSHELL_AUTHENTICATION', 'WEBSHELL_LOGOUT']
    event_data: (
        AuditEventMiddlewareAuthenticationEventData |
        AuditEventMiddlewareMethodCallEventData |
        AuditEventMiddlewareRebootShutdownEventData |
        AuditEventMiddlewareWebshellAuthenticationEventData |
        AuditEventMiddlewareWebshellLogoutEventData
    )
    service: Literal['MIDDLEWARE']
    service_data: AuditEventMiddlewareServiceData


@model
class AuditEventMiddlewareAuthentication(AuditEventMiddleware):
    event: Literal['AUTHENTICATION']
    event_data: AuditEventMiddlewareAuthenticationEventData


@model
class AuditEventMiddlewareMethodCall(AuditEventMiddleware):
    event: Literal['METHOD_CALL']
    event_data: AuditEventMiddlewareMethodCallEventData


@model
class AuditEventMiddlewareRebootShutdownCall(AuditEventMiddleware):
    event: Literal['REBOOT', 'SHUTDOWN']
    event_data: AuditEventMiddlewareRebootShutdownEventData


@model
class AuditEventMiddlewareWebshellAuthentication(AuditEventMiddleware):
    event: Literal['WEBSHELL_AUTHENTICATION']
    event_data: AuditEventMiddlewareWebshellAuthenticationEventData


@model
class AuditEventMiddlewareWebshellLogout(AuditEventMiddleware):
    event: Literal['WEBSHELL_LOGOUT']
    event_data: AuditEventMiddlewareWebshellLogoutEventData


AUDIT_EVENT_MIDDLEWARE_JSON_SCHEMAS = [
    add_attrs(replace_refs(json_schema(event_model)))
    for event_model in (
        AuditEventMiddlewareAuthentication,
        AuditEventMiddlewareMethodCall,
        AuditEventMiddlewareRebootShutdownCall,
        AuditEventMiddlewareWebshellAuthentication,
        AuditEventMiddlewareWebshellLogout,
    )
]


AUDIT_EVENT_MIDDLEWARE_PARAM_SET = convert_schema_to_set(AUDIT_EVENT_MIDDLEWARE_JSON_SCHEMAS)
