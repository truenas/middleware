"""The system key, with which this system proves its identity to TrueNAS Connect and to remote access clients.

Only middleware has the private key. truenas-connectd asks it to sign the two messages of its protocol that need a
signature. They are defined in truenas-connectd's `docs/protocol.md`.
"""

from __future__ import annotations

import asyncio
from base64 import b64decode, b64encode, urlsafe_b64encode
import errno
import hashlib
import json
from typing import TYPE_CHECKING, Any, Final

from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from truenas_connect_utils.config import get_account_id_and_system_id

from middlewared.api.base import dump
from middlewared.api.current import TrueNASConnectSignature, TrueNASConnectSignResponse
from middlewared.service import CallError

from .internal import DATASTORE, config_internal

if TYPE_CHECKING:
    from middlewared.service import ServiceContext


ALGORITHM: Final = "ecdsa-p384-sha384"
COORDINATE_LEN = 48
PUBLIC_KEY_LEN = 1 + 2 * COORDINATE_LEN
KEY_ID_CONTEXT = "truenas-connectd/key-id/v1"
HELLO_CONTEXT = "truenas-connectd/hello/v1"
ANSWER_CONTEXT = "truenas-connectd/link-answer/v1"
MAX_PAYLOAD_LEN = 4096
MAX_INTEGER = 2**53 - 1
system_key_lock = asyncio.Lock()


def decode_base64(text: Any, length: int) -> bytes:
    """Decode the only standard base64 encoding of `length` bytes."""
    if not isinstance(text, str):
        raise ValueError("expected base64")
    data = b64decode(text, validate=True)
    if len(data) != length or b64encode(data).decode() != text:
        raise ValueError(f"expected {length} bytes in base64")
    return data


def check_public_key(public_key: str) -> None:
    """Raise `ValueError` unless this is a P-384 public key: an uncompressed SEC1 point in base64."""
    raw = decode_base64(public_key, PUBLIC_KEY_LEN)
    try:
        ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP384R1(), raw)
    except UnsupportedAlgorithm as e:
        raise ValueError(str(e)) from e


def key_id(public_key: str) -> str:
    raw = b64decode(public_key)
    digest = hashlib.sha256(
        KEY_ID_CONTEXT.encode() + b"\0" + ALGORITHM.encode() + b"\0" + len(raw).to_bytes(4, "big") + raw
    ).digest()
    return urlsafe_b64encode(digest).rstrip(b"=").decode()


def generate_key() -> tuple[str, str]:
    """A new private key in PEM, and its public key."""
    key = ec.generate_private_key(ec.SECP384R1())
    private = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    public = key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return private.decode(), b64encode(public).decode()


def sign_payload(private_key: str, payload: bytes) -> str:
    key = serialization.load_pem_private_key(private_key.encode(), None)
    assert isinstance(key, ec.EllipticCurvePrivateKey)
    r, s = decode_dss_signature(key.sign(payload, ec.ECDSA(hashes.SHA384())))
    return b64encode(r.to_bytes(COORDINATE_LEN, "big") + s.to_bytes(COORDINATE_LEN, "big")).decode()


def is_integer(value: Any) -> bool:
    return type(value) is int and 0 < value <= MAX_INTEGER


def check_payload(payload: bytes, system_id: str, system_key_id: str) -> None:
    """Raise `ValueError` unless this is a `hello` or a `link.answer` of this system, in its canonical encoding.

    The key must never sign anything else, whatever truenas-connectd asks for.
    """
    if len(payload) > MAX_PAYLOAD_LEN:
        raise ValueError("payload is too long")

    fields = json.loads(payload)
    if not isinstance(fields, dict):
        raise ValueError("payload is not an object")
    # This is RFC 8785 for the values that are allowed below. It also refuses duplicate keys.
    if json.dumps(fields, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode() != payload:
        raise ValueError("payload is not in its canonical encoding")

    match fields.get("context"):
        case context if context == HELLO_CONTEXT:
            names = {"context", "nonce", "system_id", "versions"}
        case context if context == ANSWER_CONTEXT:
            names = {
                "client_nonce",
                "context",
                "fingerprint",
                "key_id",
                "lifetime",
                "nonce",
                "request_hash",
                "scope",
                "system_id",
                "version",
            }
        case _:
            raise ValueError("unknown context")
    if fields.keys() != names:
        raise ValueError("wrong fields")

    if fields["system_id"] != system_id:
        raise ValueError("wrong system_id")
    decode_base64(fields["nonce"], 32)

    if fields["context"] == HELLO_CONTEXT:
        versions = fields["versions"]
        if not isinstance(versions, list) or not versions or not all(map(is_integer, versions)):
            raise ValueError("wrong versions")
        if len(set(versions)) != len(versions):
            raise ValueError("duplicate versions")
        return

    if fields["key_id"] != system_key_id:
        raise ValueError("wrong key_id")
    if fields["scope"] != "rpc":
        raise ValueError("wrong scope")
    if not isinstance(fields["fingerprint"], str) or not fields["fingerprint"]:
        raise ValueError("wrong fingerprint")
    if not is_integer(fields["version"]) or not is_integer(fields["lifetime"]):
        raise ValueError("wrong version or lifetime")
    decode_base64(fields["client_nonce"], 32)
    decode_base64(fields["request_hash"], 32)


async def ensure_system_key(context: ServiceContext) -> str:
    """Return the public key, creating the system key if there is none."""
    async with system_key_lock:
        config = await config_internal(context)
        if config["system_private_key"] and config["system_public_key"]:
            public_key: str = config["system_public_key"]
            return public_key

        private_key, public_key = await context.to_thread(generate_key)
        await context.middleware.call(
            "datastore.update",
            DATASTORE,
            config["id"],
            {"system_private_key": private_key, "system_public_key": public_key},
        )

    entry = await context.call2(context.s.tn_connect.config)
    context.middleware.send_event("tn_connect.config", "CHANGED", fields=dump(entry))
    return public_key


async def sign_impl(context: ServiceContext, payload: str) -> TrueNASConnectSignResponse:
    config = await config_internal(context)
    creds = get_account_id_and_system_id(config)
    if creds is None or not config["system_private_key"] or not config["system_public_key"]:
        raise CallError("TrueNAS Connect is not configured")

    try:
        raw = b64decode(payload, validate=True)
        check_payload(raw, creds["system_id"], key_id(config["system_public_key"]))
    except ValueError as e:
        raise CallError(f"Refused to sign: {e}", errno.EINVAL)

    signature = await context.to_thread(sign_payload, config["system_private_key"], raw)
    return TrueNASConnectSignResponse(sigs=[TrueNASConnectSignature(alg=ALGORITHM, sig=signature)])
