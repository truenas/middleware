from typing import Literal

from middlewared.api.base import model
from middlewared.api.base.jsonschema import add_attrs, json_schema, replace_refs

from .common import AuditEvent, AuditEventVersion, convert_schema_to_set


@model
class AuditEventSudoEventData:
    vers: AuditEventVersion


@model
class AuditEventSudo(AuditEvent):
    event: Literal['ACCEPT', 'REJECT']
    event_data: AuditEventSudoEventData
    service: Literal['SUDO']


@model
class AuditEventSudoAccept(AuditEventSudo):
    event: Literal['ACCEPT']


@model
class AuditEventSudoReject(AuditEventSudo):
    event: Literal['REJECT']


AUDIT_EVENT_SUDO_JSON_SCHEMAS = [
    add_attrs(replace_refs(json_schema(model)))
    for model in (
        AuditEventSudoAccept,
        AuditEventSudoReject,
    )
]


AUDIT_EVENT_SUDO_PARAM_SET = convert_schema_to_set(AUDIT_EVENT_SUDO_JSON_SCHEMAS)
