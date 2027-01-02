from __future__ import annotations

import re
from typing import Annotated
from urllib.parse import urlsplit
import uuid

import email_validator as email_address
from zettarepl.snapshot.name import validate_snapshot_naming_schema

from middlewared.api.base.validators import email_validator, time_validator
from middlewared.utils.netbios import validate_netbios_domain, validate_netbios_name
from middlewared.utils.smb import validate_smb_share_name

from ..fields import JsonSchemaExtra, Limits

__all__ = [
    "HttpUrl", "LongString", "NonEmptyString", "LongNonEmptyString", "PositiveInt", "NonNegativeInt", "EmailStr",
    "TimeString", "NetbiosDomain", "NetbiosName", "SnapshotNameSchema", "EmailString", "SmbShareName", "LibvirtUUID",
]

DEFAULT_PORTS = {'http': 80, 'https': 443}
_UUID_HEX = re.compile(r'[0-9a-fA-F]{32}')


def normalize_libvirt_uuid(value: str) -> str:
    """Accept what libvirt accepts, and store it the way libvirt will report it.

    `virUUIDParse` takes 32 hexadecimal digits with hyphens ignored, so it rejects the braced and
    `urn:uuid:` forms that `uuid.UUID` strips -- a domain spelled either way can never be defined.
    Only a create model may use this: an entry model has to read back whatever is stored, and the
    stored string is the libvirt domain name, so normalizing on the way out would rewrite the name
    libvirt knows a defined domain by.
    """
    hexed = value.replace('-', '')
    if not _UUID_HEX.fullmatch(hexed):
        raise ValueError(
            'UUID must be 32 hexadecimal digits, optionally hyphenated '
            '(e.g. 550e8400-e29b-41d4-a716-446655440000)'
        )

    return str(uuid.UUID(hexed))


def validate_http_url(value: str) -> str:
    """Two spellings of the same address become the same string, like `https://NAS:443` and `https://nas/`."""
    url = urlsplit(value.strip())
    if url.scheme not in DEFAULT_PORTS:
        raise ValueError("URL scheme should be 'http' or 'https'")
    if not url.hostname:
        raise ValueError('URL has no host')

    user, at, _ = url.netloc.rpartition('@')
    host = f'[{url.hostname}]' if ':' in url.hostname else url.hostname
    port = '' if url.port in (None, DEFAULT_PORTS[url.scheme]) else f':{url.port}'
    return url._replace(netloc=f'{user}{at}{host}{port}', path=url.path or '/').geturl()


def validate_email_address(value: str) -> str:
    return email_address.validate_email(value, check_deliverability=False).normalized


HttpUrl = Annotated[
    str, Limits(min_length=1, max_length=2083), validate_http_url, JsonSchemaExtra(format='uri')
]
EmailStr = Annotated[str, validate_email_address, JsonSchemaExtra(format='email')]
PositiveInt = Annotated[int, Limits(gt=0)]
NonNegativeInt = Annotated[int, Limits(ge=0)]

# By default, our strings are no more than 1024 characters long. This string is 2**31-1 characters long (SQLite limit).
LongString = Annotated[str, Limits(max_length=2 ** 31 - 1)]
NonEmptyString = Annotated[str, Limits(min_length=1)]
LongNonEmptyString = Annotated[LongString, Limits(min_length=1)]
TimeString = Annotated[
    str, time_validator, JsonSchemaExtra(examples=["00:00", "06:30", "18:00", "23:00"])
]
EmailString = Annotated[str, email_validator]
NetbiosDomain = Annotated[str, validate_netbios_domain]
NetbiosName = Annotated[str, validate_netbios_name]
SmbShareName = Annotated[str, validate_smb_share_name]
SnapshotNameSchema = Annotated[str, lambda val: validate_snapshot_naming_schema(val) or val]
LibvirtUUID = Annotated[str, normalize_libvirt_uuid]
