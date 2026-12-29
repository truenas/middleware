import pytest

from contextlib import contextmanager
from middlewared.utils.crypto import generate_nt_hash
from truenas_api_client import Client

PASSWORD = "Canary1234"
NEW_PASSWORD = "Canary5678"


@contextmanager
def create_user(smb):
    with Client() as c:
        usr = c.call(
            "user.create",
            {
                "username": "smbhashuser",
                "full_name": "smbhashuser",
                "password": PASSWORD,
                "group_create": True,
                "smb": smb,
            },
        )
        try:
            yield usr
        finally:
            c.call("user.delete", usr["id"])


@pytest.fixture(scope="function")
def smb_user():
    with create_user(True) as usr:
        yield usr


@pytest.fixture(scope="function")
def non_smb_user():
    with create_user(False) as usr:
        yield usr


def stored_smbhash(user_id):
    with Client() as c:
        return c.call(
            "datastore.query", "account.bsdusers", [["id", "=", user_id]], {"get": True, "prefix": "bsdusr_"}
        )["smbhash"]


def test__create_smb_user_stores_nt_hash(smb_user):
    assert stored_smbhash(smb_user["id"]) == generate_nt_hash(PASSWORD)


def test__create_non_smb_user_stores_no_nt_hash(non_smb_user):
    assert stored_smbhash(non_smb_user["id"]) == "*"


def test__update_password_of_non_smb_user_stores_no_nt_hash(non_smb_user):
    with Client() as c:
        c.call("user.update", non_smb_user["id"], {"password": NEW_PASSWORD})

    assert stored_smbhash(non_smb_user["id"]) == "*"


def test__set_password_of_non_smb_user_stores_no_nt_hash(non_smb_user):
    with Client() as c:
        c.call("user.set_password", {"username": non_smb_user["username"], "new_password": NEW_PASSWORD})

    assert stored_smbhash(non_smb_user["id"]) == "*"


def test__disable_smb_clears_nt_hash(smb_user):
    with Client() as c:
        c.call("user.update", smb_user["id"], {"smb": False})

    assert stored_smbhash(smb_user["id"]) == "*"


def test__enable_smb_stores_nt_hash(non_smb_user):
    with Client() as c:
        c.call("user.update", non_smb_user["id"], {"smb": True, "password": NEW_PASSWORD})

    assert stored_smbhash(non_smb_user["id"]) == generate_nt_hash(NEW_PASSWORD)
