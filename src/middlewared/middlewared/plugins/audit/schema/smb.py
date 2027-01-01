from typing import Literal

from middlewared.api.base import model
from middlewared.api.base.jsonschema import add_attrs, json_schema, replace_refs

from .common import AuditEvent, AuditEventVersion, convert_schema_to_set


@model
class AuditEventSMBServiceData:
    vers: AuditEventVersion
    service: str
    session_id: str
    tcon_id: str


@model
class AuditEventSMB(AuditEvent):
    service: Literal['SMB']
    service_data: AuditEventSMBServiceData


@model
class AuditEventSMBResult:
    type: Literal['NTSTATUS', 'UNIX']
    value_raw: int
    value_parsed: str


@model
class AuditEventSMBResultNTStatus(AuditEventSMBResult):
    type: Literal['NTSTATUS']


@model
class AuditEventSMBResultUnix(AuditEventSMBResult):
    type: Literal['UNIX']


@model
class AuditEventSMBUnixToken:
    uid: int
    gid: int
    groups: list[int]


@model
class AuditEventSMBRenameDstFile:
    path: str
    stream: str
    snap: str


@model
class AuditEventSMBRenameSrcFile(AuditEventSMBRenameDstFile):
    file_type: Literal['BLOCK', 'CHARACTER', 'FIFO', 'REGULAR', 'DIRECTORY', 'SYMLINK']


@model
class AuditEventSMBFile(AuditEventSMBRenameDstFile):
    type: Literal['BLOCK', 'CHARACTER', 'FIFO', 'REGULAR', 'DIRECTORY', 'SYMLINK']
    name: str


@model
class AuditEventDataSMBFileHandle:
    type: Literal['DEV_INO', 'UUID']
    value: str


@model
class AuditEventSMBFileHandleOuter:
    handle: AuditEventDataSMBFileHandle


@model
class AuditEventSMBAuthenticationEventData:
    logonId: str
    logonType: int
    localAddress: str
    remoteAddress: str
    serviceDescription: str
    authDescription: str
    clientDomain: str
    clientAccount: str
    workstation: str
    becameAccount: str
    becameDomain: str
    becameSid: str
    mappedAccount: str
    mappedDomain: str
    netlogonComputer: str
    netlogonTrustAccount: str
    netlogonNegotiateFlags: str
    netlogonSecureChannelType: str
    netlogonTrustAccountSid: str
    passwordType: str
    result: AuditEventSMBResultNTStatus
    vers: AuditEventVersion


@model
class AuditEventSMBAuthentication(AuditEventSMB):
    event: Literal['AUTHENTICATION']
    event_data: AuditEventSMBAuthenticationEventData


@model
class AuditEventSMBConnectEventData:
    host: str
    unix_token: AuditEventSMBUnixToken
    result: AuditEventSMBResultUnix
    vers: AuditEventVersion


@model
class AuditEventSMBConnect(AuditEventSMB):
    event: Literal['CONNECT']
    event_data: AuditEventSMBConnectEventData


@model
class AuditEventSMBDisconnectOperations:
    create: str
    close: str
    read: str
    write: str


@model
class AuditEventSMBDisconnectEventData:
    host: str
    unix_token: AuditEventSMBUnixToken
    operations: AuditEventSMBDisconnectOperations
    result: AuditEventSMBResultUnix
    vers: AuditEventVersion


@model
class AuditEventSMBDisconnect(AuditEventSMB):
    event: Literal['DISCONNECT']
    event_data: AuditEventSMBDisconnectEventData


@model
class AuditEventSMBCreateParameters:
    DesiredAccess: str
    FileAttributes: str
    ShareAccess: str
    CreateDisposition: Literal['SUPERSEDE', 'OVERWRITE_IF', 'OPEN', 'CREATE', 'OPEN_IF', 'UNKNOWN']
    CreateOptions: str


@model
class AuditEventSMBCreateEventData:
    parameters: AuditEventSMBCreateParameters
    file_type: Literal['BLOCK', 'CHARACTER', 'FIFO', 'REGULAR', 'DIRECTORY', 'SYMLINK']
    file: AuditEventSMBFile
    result: AuditEventSMBResultNTStatus
    vers: AuditEventVersion


@model
class AuditEventSMBCreate(AuditEventSMB):
    event: Literal['CREATE']
    event_data: AuditEventSMBCreateEventData


@model
class AuditEventSMBCloseOperations:
    read_cnt: str
    read_bytes: str
    write_cnt: str
    write_bytes: str


@model
class AuditEventSMBCloseEventData:
    file: AuditEventSMBFileHandleOuter
    operations: AuditEventSMBCloseOperations
    result: AuditEventSMBResultUnix
    vers: AuditEventVersion


@model
class AuditEventSMBClose(AuditEventSMB):
    event: Literal['CLOSE']
    event_data: AuditEventSMBCloseEventData


@model
class AuditEventSMBSetAttrEventData:
    attr_type: Literal['DOSMODE', 'TIMESTAMP']
    dosmode: str
    ts: dict
    file: AuditEventSMBFileHandleOuter
    result: AuditEventSMBResultUnix
    vers: AuditEventVersion


@model
class AuditEventSMBSetAttr(AuditEventSMB):
    event: Literal['SET_ATTR']
    event_data: AuditEventSMBSetAttrEventData


@model
class AuditEventSMBRenameEventData:
    src_file: AuditEventSMBRenameSrcFile
    dst_file: AuditEventSMBRenameDstFile
    result: AuditEventSMBResultUnix
    vers: AuditEventVersion


@model
class AuditEventSMBRename(AuditEventSMB):
    event: Literal['RENAME']
    event_data: AuditEventSMBRenameEventData


@model
class AuditEventSMBUnlinkEventData:
    file: AuditEventSMBFile
    result: AuditEventSMBResultUnix
    vers: AuditEventVersion


@model
class AuditEventSMBUnlink(AuditEventSMB):
    event: Literal['UNLINK']
    event_data: AuditEventSMBUnlinkEventData


@model
class AuditEventSMBReadEventData:
    file: AuditEventSMBFileHandleOuter
    result: AuditEventSMBResultUnix
    vers: AuditEventVersion


@model
class AuditEventSMBRead(AuditEventSMB):
    event: Literal['READ']
    event_data: AuditEventSMBReadEventData


@model
class AuditEventSMBWriteEventData:
    file: AuditEventSMBFileHandleOuter
    result: AuditEventSMBResultUnix
    vers: AuditEventVersion


@model
class AuditEventSMBWrite(AuditEventSMB):
    event: Literal['WRITE']
    event_data: AuditEventSMBWriteEventData


@model
class AuditEventSMBOffloadReadEventData:
    file: AuditEventSMBFileHandleOuter
    result: AuditEventSMBResultNTStatus
    vers: AuditEventVersion


@model
class AuditEventSMBOffloadRead(AuditEventSMB):
    event: Literal['OFFLOAD_READ']
    event_data: AuditEventSMBOffloadReadEventData


@model
class AuditEventSMBOffloadWriteEventData:
    file: AuditEventSMBFileHandleOuter
    result: AuditEventSMBResultNTStatus
    vers: AuditEventVersion


@model
class AuditEventSMBOffloadWrite(AuditEventSMB):
    event: Literal['OFFLOAD_WRITE']
    event_data: AuditEventSMBOffloadWriteEventData


@model
class AuditEventSMBSetACLEventData:
    file: AuditEventSMBFile
    secinfo: str
    sd: str
    result: AuditEventSMBResultNTStatus
    vers: AuditEventVersion


@model
class AuditEventSMBSetACL(AuditEventSMB):
    event: Literal['SET_ACL']
    event_data: AuditEventSMBSetACLEventData


@model
class AuditEventSMBFSCTLFunction:
    raw: str
    parsed: str


@model
class AuditEventSMBFSCTLEventData:
    function: AuditEventSMBFSCTLFunction
    file: AuditEventSMBFileHandleOuter
    result: AuditEventSMBResultNTStatus
    vers: AuditEventVersion


@model
class AuditEventSMBFSCTL(AuditEventSMB):
    event: Literal['FSCTL']
    event_data: AuditEventSMBFSCTLEventData


@model
class AuditEventSMBSetQuotaQt:
    type: Literal['USER', 'GROUP']
    bsize: str
    soflimit: str
    hardlimit: str
    isoftlimit: str
    ihardlimit: str


@model
class AuditEventSMBSetQuotaEventData:
    qt: AuditEventSMBSetQuotaQt
    result: AuditEventSMBResultUnix
    vers: AuditEventVersion


@model
class AuditEventSMBSetQuota(AuditEventSMB):
    event: Literal['SET_QUOTA']
    event_data: AuditEventSMBSetQuotaEventData


# Below are schema classes for the full SMB audit events that are written to the
# auditing database and returned in `audit.query` requests. We start with a generic
# base instance and then extend a copy of the generalized event with event-specific
# `event_data` defined above.


AUDIT_EVENT_SMB_JSON_SCHEMAS = [
    add_attrs(replace_refs(json_schema(event_model)))
    for event_model in (
        AuditEventSMBAuthentication,
        AuditEventSMBConnect,
        AuditEventSMBDisconnect,
        AuditEventSMBCreate,
        AuditEventSMBClose,
        AuditEventSMBSetAttr,
        AuditEventSMBRename,
        AuditEventSMBUnlink,
        AuditEventSMBRead,
        AuditEventSMBWrite,
        AuditEventSMBOffloadRead,
        AuditEventSMBOffloadWrite,
        AuditEventSMBSetACL,
        AuditEventSMBFSCTL,
        AuditEventSMBSetQuota,
    )
]


AUDIT_EVENT_SMB_PARAM_SET = convert_schema_to_set(AUDIT_EVENT_SMB_JSON_SCHEMAS)
