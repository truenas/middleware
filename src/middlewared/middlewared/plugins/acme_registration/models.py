from __future__ import annotations

from middlewared.api.base import LongString, Multiline, model


@model
class JWKCreate:
    key_size: int = 2048
    public_exponent: int = 65537


@model
class ACMERegistrationBody:
    id: int
    status: str
    key: Multiline[LongString]


@model
class ACMERegistrationEntry:
    id: int
    uri: str
    directory: str
    tos: str
    new_account_uri: str
    new_nonce_uri: str
    new_order_uri: str
    revoke_cert_uri: str
    body: ACMERegistrationBody


@model
class ACMERegistrationCreate:
    tos: bool = False
    JWK_create: JWKCreate = JWKCreate()
    acme_directory_uri: str


@model
class ACMERegistrationCreateArgs:
    acme_registration_create: ACMERegistrationCreate


@model
class ACMERegistrationCreateResult:
    result: ACMERegistrationEntry
