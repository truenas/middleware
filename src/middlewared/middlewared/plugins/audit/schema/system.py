from typing import Literal

from middlewared.api.base import model
from middlewared.api.base.jsonschema import add_attrs, json_schema, replace_refs

from .common import AuditEvent, convert_schema_to_set


@model
class AuditEventSystemEventDataSyscall:
    tty: str | None
    SYSCALL: str
    auid: int
    AUID: str
    uid: int
    UID: str
    gid: int
    GID: str


@model
class AuditEventSystemLoginEventData:
    proctitle: str
    syscall: AuditEventSystemEventDataSyscall


@model
class AuditEventSystemPrivilegedEventData:
    proctitle: str
    syscall: AuditEventSystemEventDataSyscall
    cwd: str


@model
class AuditEventSystemEscalationEventData(AuditEventSystemPrivilegedEventData):
    # Same as Privileged Event (for now)
    pass


@model
class AuditEventSystem(AuditEvent):
    event: Literal['LOGIN', 'PRIVILEGED', 'ESCALATION']
    event_data: (
        AuditEventSystemLoginEventData |
        AuditEventSystemPrivilegedEventData |
        AuditEventSystemEscalationEventData
    )
    service: Literal['SYSTEM']


@model
class AuditEventSystemLogin(AuditEventSystem):
    event: Literal['LOGIN']
    event_data: AuditEventSystemLoginEventData


@model
class AuditEventSystemPrivileged(AuditEventSystem):
    event: Literal['PRIVILEGED']
    event_data: AuditEventSystemPrivilegedEventData


@model
class AuditEventSystemEscalation(AuditEventSystem):
    event: Literal['ESCALATION']
    event_data: AuditEventSystemEscalationEventData


AUDIT_EVENT_SYSTEM_JSON_SCHEMAS = [
    add_attrs(replace_refs(json_schema(event_model)))
    for event_model in (
        AuditEventSystemLogin,
        AuditEventSystemPrivileged,
        AuditEventSystemEscalation,
    )
]


AUDIT_EVENT_SYSTEM_PARAM_SET = convert_schema_to_set(AUDIT_EVENT_SYSTEM_JSON_SCHEMAS)
