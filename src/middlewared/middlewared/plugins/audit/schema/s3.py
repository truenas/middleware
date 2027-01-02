from typing import Literal

from middlewared.api.base import model
from middlewared.api.base.jsonschema import add_attrs, json_schema, replace_refs

from .common import AuditEvent, AuditEventVersion, convert_schema_to_set

# The S3 daemon (s3d) emits one kernel-audit record per audited request;
# the audit_rules handler recognizes them by their op=s3d: vocabulary and
# emits them under the TNAUDIT_S3 ident with the envelope and per-event
# field sets below. The producer's contract is AUDIT.md in the truenas_s3
# repository; the event name is the S3 wire operation, verbatim.

# The bucket-configuration probes route as one operation whose rendering
# names the probed subresource. The names are the daemon's BucketProbe
# variants, verbatim; ObjectLock is no longer among them — the lock
# configuration pair became operations of its own — and is kept here for
# records written while it was.
S3_PROBE_EVENTS = tuple(
    f"GetBucketProbe({probe})"
    for probe in (
        "Accelerate",
        "Analytics",
        "Cors",
        "Encryption",
        "IntelligentTiering",
        "Inventory",
        "Lifecycle",
        "Logging",
        "Metrics",
        "Notification",
        "ObjectLock",
        "OwnershipControls",
        "Policy",
        "PolicyStatus",
        "PublicAccessBlock",
        "Replication",
        "RequestPayment",
        "Tagging",
        "Website",
    )
)


@model
class AuditEventS3ServiceData:
    vers: AuditEventVersion


@model
class AuditEventS3EventData:
    """The envelope every S3 record carries.

    `record_type` is the kernel-audit class the daemon originated the
    record as: TRUSTED_APP is an executed operation, USER_AUTH a request
    refused before a principal existed, USER_ACCT an account the
    identity gate refused, and DAC_CHECK a discretionary denial.
    `status` and `err` are absent together on a request that died
    without an answer.
    """

    vers: AuditEventVersion
    record_type: Literal["TRUSTED_APP", "USER_AUTH", "USER_ACCT", "DAC_CHECK"]
    req: str
    acct_uid: int | None = None
    keyid: str | None = None
    bucket: str | None = None
    obj: str | None = None
    ver: str | None = None
    status: int | None = None
    err: str | None = None
    bytes_in: int
    bytes_out: int
    clipped: bool | None = None


@model
class AuditEventS3(AuditEvent):
    event_data: AuditEventS3EventData
    service: Literal["S3"]
    service_data: AuditEventS3ServiceData


@model
class AuditEventS3ReadEventData(AuditEventS3EventData):
    range: str | None = None


@model
class AuditEventS3Read(AuditEventS3):
    event: Literal["GetObject", "HeadObject"]
    event_data: AuditEventS3ReadEventData


@model
class AuditEventS3PutEventData(AuditEventS3EventData):
    size: int | None = None


@model
class AuditEventS3Put(AuditEventS3):
    event: Literal["PutObject"]
    event_data: AuditEventS3PutEventData


@model
class AuditEventS3CopyEventData(AuditEventS3EventData):
    src_bucket: str | None = None
    src_obj: str | None = None
    src_ver: str | None = None


@model
class AuditEventS3Copy(AuditEventS3):
    event: Literal["CopyObject"]
    event_data: AuditEventS3CopyEventData


@model
class AuditEventS3DeleteEventData(AuditEventS3EventData):
    marker: bool | None = None
    bypass: bool | None = None


@model
class AuditEventS3Delete(AuditEventS3):
    event: Literal["DeleteObject"]
    event_data: AuditEventS3DeleteEventData


@model
class AuditEventS3BatchDeleteEventData(AuditEventS3EventData):
    """One record for the whole batch: counts partitioning an ordered
    key list, truncated to the record's size budget with the remainder
    accounted."""

    deleted: int | None = None
    denied: int | None = None
    errors: int | None = None
    objs: list[str] | None = None
    obj_vers: list[str | None] | None = None
    truncated: int | None = None
    bypass: bool | None = None


@model
class AuditEventS3BatchDelete(AuditEventS3):
    event: Literal["DeleteObjects"]
    event_data: AuditEventS3BatchDeleteEventData


@model
class AuditEventS3UploadEventData(AuditEventS3EventData):
    upload: str | None = None


@model
class AuditEventS3Upload(AuditEventS3):
    event: Literal[
        "CreateMultipartUpload",
        "AbortMultipartUpload",
        "ListParts",
    ]
    event_data: AuditEventS3UploadEventData


@model
class AuditEventS3PartEventData(AuditEventS3EventData):
    upload: str | None = None
    part: int | None = None
    size: int | None = None


@model
class AuditEventS3Part(AuditEventS3):
    event: Literal["UploadPart"]
    event_data: AuditEventS3PartEventData


@model
class AuditEventS3PartCopyEventData(AuditEventS3EventData):
    upload: str | None = None
    part: int | None = None
    src_bucket: str | None = None
    src_obj: str | None = None
    src_ver: str | None = None


@model
class AuditEventS3PartCopy(AuditEventS3):
    event: Literal["UploadPartCopy"]
    event_data: AuditEventS3PartCopyEventData


@model
class AuditEventS3CompleteEventData(AuditEventS3EventData):
    upload: str | None = None
    parts: int | None = None


@model
class AuditEventS3Complete(AuditEventS3):
    event: Literal["CompleteMultipartUpload"]
    event_data: AuditEventS3CompleteEventData


@model
class AuditEventS3ListingEventData(AuditEventS3EventData):
    prefix: str | None = None


@model
class AuditEventS3Listing(AuditEventS3):
    event: Literal["ListObjects", "ListObjectsV2", "ListObjectVersions", "ListMultipartUploads"]
    event_data: AuditEventS3ListingEventData


@model
class AuditEventS3AccountEventData(AuditEventS3EventData):
    n: int | None = None


@model
class AuditEventS3Account(AuditEventS3):
    event: Literal["ListBuckets"]
    event_data: AuditEventS3AccountEventData


@model
class AuditEventS3BucketRead(AuditEventS3):
    event: Literal[
        "HeadBucket",
        "GetBucketLocation",
        "GetBucketVersioning",
        *S3_PROBE_EVENTS,
    ]
    event_data: AuditEventS3EventData


@model
class AuditEventS3ObjectConfigEventData(AuditEventS3EventData):
    """What a retention or legal-hold write set. `retain_until` is unix
    seconds; `lock_mode` and `retain_until` are absent when retention was
    cleared."""

    lock_mode: Literal["GOVERNANCE", "COMPLIANCE"] | None = None
    retain_until: int | None = None
    legal_hold: Literal["ON", "OFF"] | None = None
    bypass: bool | None = None


@model
class AuditEventS3ObjectConfig(AuditEventS3):
    """An object's configuration surfaces — tags, retention, legal hold,
    ACL. The envelope's `obj`/`ver` name the object."""

    event: Literal[
        "GetObjectTagging",
        "PutObjectTagging",
        "DeleteObjectTagging",
        "GetObjectRetention",
        "PutObjectRetention",
        "GetObjectLegalHold",
        "PutObjectLegalHold",
        "GetObjectAcl",
        "PutObjectAcl",
    ]
    event_data: AuditEventS3ObjectConfigEventData


@model
class AuditEventS3BucketConfig(AuditEventS3):
    """The bucket plane: the bucket ACL pair, the lock-configuration pair
    (bucket-scoped despite the name), versioning state, the bucket policy,
    and the bucket lifecycle itself. Envelope-only records."""

    event: Literal[
        "GetBucketAcl",
        "PutBucketAcl",
        "GetObjectLockConfiguration",
        "PutObjectLockConfiguration",
        "PutBucketVersioning",
        "CreateBucket",
        "DeleteBucket",
        "GetBucketPolicy",
        "PutBucketPolicy",
        "DeleteBucketPolicy",
    ]
    event_data: AuditEventS3EventData


AUDIT_EVENT_S3_JSON_SCHEMAS = [
    add_attrs(replace_refs(json_schema(event_model)))
    for event_model in (
        AuditEventS3Read,
        AuditEventS3Put,
        AuditEventS3Copy,
        AuditEventS3Delete,
        AuditEventS3BatchDelete,
        AuditEventS3Upload,
        AuditEventS3Part,
        AuditEventS3PartCopy,
        AuditEventS3Complete,
        AuditEventS3Listing,
        AuditEventS3Account,
        AuditEventS3BucketRead,
        AuditEventS3ObjectConfig,
        AuditEventS3BucketConfig,
    )
]


AUDIT_EVENT_S3_PARAM_SET = convert_schema_to_set(AUDIT_EVENT_S3_JSON_SCHEMAS)
