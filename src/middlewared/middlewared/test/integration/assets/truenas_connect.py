from base64 import b64encode, urlsafe_b64encode
import contextlib
import hashlib

from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from middlewared.test.integration.utils import call


def key_id(public_key: bytes) -> str:
    """As defined by truenas-connectd's protocol."""
    data = b"truenas-connectd/key-id/v1\0ecdsa-p384-sha384\0" + len(public_key).to_bytes(4, "big") + public_key
    return urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip("=")


def client_key() -> dict[str, str]:
    """A new key of a remote access client."""
    public_key = (
        ec.generate_private_key(ec.SECP384R1()).public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
    )
    return {"key_id": key_id(public_key), "public_key": b64encode(public_key).decode()}


@contextlib.contextmanager
def enrolled_key(account: str):
    key = client_key()
    call("tn_connect.enroll_key", {"name": "test client", "public_key": key["public_key"], "account": account})
    try:
        yield key
    finally:
        if any(k["key_id"] == key["key_id"] for k in call("tn_connect.enrolled_keys")):
            call("tn_connect.revoke_key", key["key_id"])


@contextlib.contextmanager
def remote_access(**settings):
    """Allow remote access without registering the system with TrueNAS Connect. Yields the system id.

    This changes the database only, so truenas-connectd does not notice it."""
    old = call("datastore.config", "truenas_connect")
    details = old["registration_details"] or {"account_id": "test-account", "system_id": "test-system"}
    call(
        "datastore.update",
        "truenas_connect",
        old["id"],
        {"registration_details": details, "remote_access_enabled": True, "kill_switch_engaged": False} | settings,
    )
    try:
        yield details["system_id"]
    finally:
        call(
            "datastore.update",
            "truenas_connect",
            old["id"],
            {k: old[k] for k in ("registration_details", "remote_access_enabled", "kill_switch_engaged")},
        )
