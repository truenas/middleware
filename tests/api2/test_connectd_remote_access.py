from base64 import b64decode, b64encode
from concurrent.futures import ThreadPoolExecutor
import json

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
import pytest

from middlewared.service_exception import CallError, ValidationErrors
from middlewared.test.integration.assets.account import group, unprivileged_user, unprivileged_user_client
from middlewared.test.integration.assets.privilege import privilege
from middlewared.test.integration.assets.truenas_connect import client_key, enrolled_key, key_id, remote_access
from middlewared.test.integration.utils import call
from middlewared.test.integration.utils.client import client

NONCE = b64encode(b"\x11" * 32).decode()


def encode(fields):
    return json.dumps(fields, separators=(",", ":"), sort_keys=True).encode()


def hello(system_id):
    return {"context": "truenas-connectd/hello/v1", "nonce": NONCE, "system_id": system_id, "versions": [1]}


def answer(system_id, system_key_id):
    return {
        "client_nonce": NONCE,
        "context": "truenas-connectd/link-answer/v1",
        "fingerprint": "sha-256 AA:BB",
        "key_id": system_key_id,
        "lifetime": 3600,
        "nonce": NONCE,
        "request_hash": NONCE,
        "scope": "rpc",
        "system_id": system_id,
        "version": 1,
    }


def sign(payload):
    return call("tn_connect.sign", {"payload": b64encode(payload).decode()})


@pytest.fixture
def system():
    # Enrolling a key creates the system key if there is none.
    with remote_access() as system_id, enrolled_key("root"):
        public_key = b64decode(call("tn_connect.config")["system_public_key"])
        yield system_id, public_key, key_id(public_key)


def test_signs_the_messages_of_the_daemon(system):
    system_id, public_key, system_key_id = system
    verifier = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP384R1(), public_key)

    for fields in (hello(system_id), answer(system_id, system_key_id)):
        payload = encode(fields)
        (signature,) = sign(payload)["sigs"]
        assert signature["alg"] == "ecdsa-p384-sha384"
        raw = b64decode(signature["sig"])
        assert len(raw) == 96
        der = encode_dss_signature(int.from_bytes(raw[:48], "big"), int.from_bytes(raw[48:], "big"))
        verifier.verify(der, payload, ec.ECDSA(hashes.SHA384()))


@pytest.mark.parametrize(
    "change",
    [
        {"context": "truenas-connectd/link-request/v1"},
        {"system_id": "another"},
        {"key_id": "another"},
        {"scope": "http"},
        {"nonce": "AAAA"},
        {"lifetime": 0},
        {"lifetime": True},
        {"version": 1.5},
        {"extra": 1},
    ],
)
def test_signs_nothing_else(system, change):
    system_id, _, system_key_id = system
    with pytest.raises(CallError, match="Refused to sign"):
        sign(encode(answer(system_id, system_key_id) | change))


def test_signs_only_the_canonical_encoding(system):
    payload = json.dumps(hello(system[0]), sort_keys=True).encode()
    for data in (payload, b"not json", b"[]"):
        with pytest.raises(CallError, match="Refused to sign"):
            sign(data)


def test_private_key_is_not_in_the_config(system):
    assert "system_private_key" not in call("tn_connect.config")


def test_users_manage_the_keys_of_their_own_account():
    with (
        enrolled_key("root") as root_key,
        unprivileged_user_client(["SYSTEM_GENERAL_READ"]) as c,
    ):
        key = client_key()
        result = c.call("tn_connect.enroll_key", {"name": "phone", "public_key": key["public_key"]})
        assert result == {
            "key_id": key["key_id"],
            "system_public_key": call("tn_connect.config")["system_public_key"],
        }
        (entry,) = c.call("tn_connect.enrolled_keys")
        assert entry["key_id"] == key["key_id"]
        assert entry["name"] == "phone"
        assert entry["account"] == c.username
        assert {root_key["key_id"], key["key_id"]} <= {k["key_id"] for k in call("tn_connect.enrolled_keys")}

        with pytest.raises(CallError, match="another account"):
            c.call(
                "tn_connect.enroll_key",
                {"name": "phone", "public_key": client_key()["public_key"], "account": "root"},
            )
        with pytest.raises(CallError, match="not enrolled"):
            c.call("tn_connect.revoke_key", root_key["key_id"])

        c.call("tn_connect.revoke_key", key["key_id"])
        assert c.call("tn_connect.enrolled_keys") == []


def test_administrator_manages_the_keys_of_every_account():
    with unprivileged_user_client(["TRUENAS_CONNECT_WRITE"]) as c:
        key = client_key()
        c.call("tn_connect.enroll_key", {"name": "phone", "public_key": key["public_key"], "account": "root"})
        assert key["key_id"] in {k["key_id"] for k in c.call("tn_connect.enrolled_keys")}
        c.call("tn_connect.revoke_key", key["key_id"])
        assert key["key_id"] not in {k["key_id"] for k in c.call("tn_connect.enrolled_keys")}


def test_invalid_keys_are_not_enrolled():
    def enroll(public_key, account="root"):
        call("tn_connect.enroll_key", {"name": "phone", "public_key": public_key, "account": account})

    valid = client_key()["public_key"]
    off_curve = bytearray(b64decode(valid))
    off_curve[-1] ^= 1
    for public_key in ("invalid", b64encode(b"\x04" * 65).decode(), b64encode(off_curve).decode()):
        with pytest.raises(ValidationErrors, match="P-384"):
            enroll(public_key)

    with pytest.raises(ValidationErrors, match="does not exist"):
        enroll(valid, "nonexistent")
    with pytest.raises(ValidationErrors, match="no API access"):
        enroll(valid, "nobody")
    with enrolled_key("root") as key, pytest.raises(ValidationErrors, match="already enrolled"):
        enroll(key["public_key"])


def test_number_of_keys_is_limited():
    with unprivileged_user_client(["SYSTEM_GENERAL_READ"]) as c:

        def enroll(_):
            try:
                c.call("tn_connect.enroll_key", {"name": "phone", "public_key": client_key()["public_key"]})
            except ValidationErrors as e:
                return str(e)

        with ThreadPoolExecutor(15) as pool:
            errors = [error for error in pool.map(enroll, range(30)) if error is not None]

        assert len(c.call("tn_connect.enrolled_keys")) == 20
        assert len(errors) == 10 and all("already has 20 keys" in error for error in errors)


def test_changes_are_announced():
    with client() as c:
        events = []
        c.subscribe("tn_connect.enrolled_keys", lambda mtype, **message: events.append(message), sync=True)
        with enrolled_key("root") as key:
            pass
        c.call("core.ping")

    enrolled, revoked = [{k["key_id"] for k in event["fields"]["keys"]} for event in events]
    assert key["key_id"] in enrolled
    assert key["key_id"] not in revoked


def test_deleting_a_user_revokes_their_keys():
    with unprivileged_user(
        username="connectd_deleted",
        group_name="connectd_deleted",
        privilege_name="connectd_deleted",
        web_shell=False,
        roles=["SYSTEM_GENERAL_READ"],
    ) as u:
        key = client_key()
        call("tn_connect.enroll_key", {"name": "phone", "public_key": key["public_key"], "account": u.username})

    assert call("datastore.query", "truenas_connect.enrolled_key", [["key_id", "=", key["key_id"]]]) == []


def test_deleting_a_group_revokes_the_keys_of_its_deleted_users():
    name = "connectd_group"
    with group({"name": name}) as g:
        call("user.create", {"username": name, "full_name": name, "group": g["id"], "password": "test1234"})
        try:
            with privilege(
                {
                    "name": name,
                    "local_groups": [g["gid"]],
                    "ds_groups": [],
                    "roles": ["SYSTEM_GENERAL_READ"],
                    "web_shell": False,
                }
            ):
                key = client_key()
                call("tn_connect.enroll_key", {"name": "phone", "public_key": key["public_key"], "account": name})
        finally:
            call("group.delete", g["id"], {"delete_users": True})

    assert call("datastore.query", "truenas_connect.enrolled_key", [["key_id", "=", key["key_id"]]]) == []


def test_keys_of_a_locked_user_cant_be_used():
    def login_error():
        return call("tn_connect.remote_login_error", key["key_id"], name)

    name = "connectd_locked"
    with (
        remote_access(),
        unprivileged_user(
            username=name,
            group_name=name,
            privilege_name=name,
            web_shell=False,
            roles=["SYSTEM_GENERAL_READ"],
        ),
        enrolled_key(name) as key,
        client() as c,
    ):
        events = []
        c.subscribe("tn_connect.enrolled_keys", lambda mtype, **message: events.append(message), sync=True)
        user = call("user.query", [["username", "=", name]], {"get": True})
        assert login_error() is None
        call("user.update", user["id"], {"locked": True})
        assert login_error() == "The account is locked"
        call("user.update", user["id"], {"locked": False})
        assert login_error() is None
        c.call("core.ping")

    revoked = [k["revoked"] for event in events for k in event["fields"]["keys"] if k["key_id"] == key["key_id"]]
    assert revoked == [True, False]


def test_deregistration_replaces_the_system_key_and_revokes_all_keys():
    config = call("tn_connect.config")
    assert not config["enabled"], "This test would remove this system's registration and license"

    call("datastore.update", "truenas_connect", config["id"], {"enabled": True, "status": "CONFIGURED"})
    try:
        with enrolled_key("root"):
            old_key = call("tn_connect.config")["system_public_key"]
            call("tn_connect.handle_deregistration")
            assert call("tn_connect.config")["system_public_key"] is None
            assert call("tn_connect.enrolled_keys") == []

        with enrolled_key("root"):
            assert call("tn_connect.config")["system_public_key"] not in (None, old_key)
    finally:
        call("datastore.update", "truenas_connect", config["id"], {k: config[k] for k in ("enabled", "status")})
        call("alert.oneshot_delete", "TNCDisabledAutoUnconfigured")


def test_remote_access_requires_truenas_connect():
    config = call("tn_connect.config")
    call("datastore.update", "truenas_connect", config["id"], {"enabled": False})
    try:
        with pytest.raises(ValidationErrors, match="must be enabled"):
            call("tn_connect.update", {"remote_access_enabled": True})
        # Turning it off always works
        assert not call("tn_connect.update", {"remote_access_enabled": False})["remote_access_enabled"]
    finally:
        call(
            "datastore.update",
            "truenas_connect",
            config["id"],
            {k: config[k] for k in ("enabled", "remote_access_enabled")},
        )
