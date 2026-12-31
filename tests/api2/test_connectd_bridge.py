from base64 import b64encode
import json
import shlex

import pytest

from middlewared.test.integration.assets.account import unprivileged_user, user as create_user
from middlewared.test.integration.assets.api_key import api_key
from middlewared.test.integration.assets.truenas_connect import client_key, enrolled_key, remote_access
from middlewared.test.integration.utils import call, ssh
from middlewared.test.integration.utils.audit import expect_audit_log

SOCKET = "/run/middleware/middlewared-connectd.sock"
HEADERS = {
    "X-Connectd-Session": "session-1",
    "X-Connectd-Key-Id": "key-1",
    "X-Connectd-Client-Addr": "203.0.113.7",
    "X-Connectd-Path-Addr": "198.51.100.5",
}
# Runs on the NAS. Makes the calls over one connection, as truenas-connectd does for a data channel, and prints the
# replies and the close code, if middleware closes it.
CLIENT = """
import asyncio, json, sys
import aiohttp

async def main(path, headers, calls):
    replies = []
    async with aiohttp.ClientSession(connector=aiohttp.UnixConnector(path)) as session:
        async with session.ws_connect("http://localhost/api/current", headers=headers) as ws:
            for id_, (method, params) in enumerate(calls):
                try:
                    await ws.send_json({"jsonrpc": "2.0", "id": id_, "method": method, "params": params})
                except ConnectionError:
                    break
                async for msg in ws:
                    reply = msg.json()
                    if reply.get("id") == id_:
                        replies.append(reply)
                        break
                else:
                    break
        print(json.dumps({"replies": replies, "close_code": ws.close_code}))

asyncio.run(main(*json.loads(sys.argv[1])))
"""


def bridge(calls, headers=HEADERS, user="truenas-connectd"):
    args = json.dumps([SOCKET, headers, calls])
    return json.loads(ssh(f"sudo -u {user} python3 -c {shlex.quote(CLIENT)} {shlex.quote(args)}"))


def login(username, password):
    return ["auth.login_ex", [{"mechanism": "PASSWORD_PLAIN", "username": username, "password": password}]]


@pytest.fixture(scope="module")
def user():
    with unprivileged_user(
        username="connectd_bridge",
        group_name="connectd_bridge",
        privilege_name="connectd_bridge",
        web_shell=False,
        roles=["AUTH_SESSIONS_READ"],
    ) as user:
        yield user


def login_response(user, key_id):
    (reply,) = bridge([login(user.username, user.password)], HEADERS | {"X-Connectd-Key-Id": key_id})["replies"]
    return reply["result"]["response_type"]


def test_socket_belongs_to_the_daemon():
    assert ssh(f"stat -c '%U:%G %a' {SOCKET}").strip() == "truenas-connectd:truenas-connectd 600"


def test_client_is_not_logged_in_automatically():
    # Unlike the daemon itself on middlewared.sock
    (reply,) = bridge([["auth.me", []]])["replies"]

    assert reply["error"]["data"]["errname"] == "ENOTAUTHENTICATED"


@pytest.mark.parametrize(
    "headers,user",
    [
        ({}, "truenas-connectd"),
        ({k: v for k, v in HEADERS.items() if k != "X-Connectd-Key-Id"}, "truenas-connectd"),
        (HEADERS | {"X-Connectd-Client-Addr": "invalid"}, "truenas-connectd"),
        # root can open the socket whatever its permissions are
        (HEADERS, "root"),
    ],
)
def test_unidentified_client_is_refused(headers, user):
    assert bridge([["core.ping", []]], headers, user)["replies"] == []


@pytest.mark.parametrize(
    "headers",
    [
        HEADERS,
        HEADERS | {"X-Connectd-Client-Addr": "2001:db8::7"},
        # The daemon doesn't always know the addresses
        {k: v for k, v in HEADERS.items() if not k.endswith("Addr")},
    ],
)
def test_client_logs_in_with_its_own_credentials(user, headers):
    with remote_access(), enrolled_key(user.username) as key:
        headers = headers | {"X-Connectd-Key-Id": key["key_id"]}
        logged_in, me, sessions = bridge(
            [
                login(user.username, user.password),
                ["auth.me", []],
                ["auth.sessions", [[["current", "=", True]], {"get": True}]],
            ],
            headers,
        )["replies"]

        assert logged_in["result"]["response_type"] == "SUCCESS"
        assert me["result"]["pw_name"] == user.username
        addr = headers.get("X-Connectd-Client-Addr", "unknown address")
        assert sessions["result"]["origin"] == f"{addr} via TrueNAS Connect (session=session-1 key={key['key_id']})"
        assert sessions["result"]["secure_transport"]


def test_key_only_logs_in_to_its_account(user):
    with remote_access():
        assert login_response(user, client_key()["key_id"]) == "AUTH_ERR"

        with enrolled_key("root") as key:
            assert login_response(user, key["key_id"]) == "AUTH_ERR"

        with enrolled_key(user.username) as key:
            assert login_response(user, key["key_id"]) == "SUCCESS"
        # Revoked
        assert login_response(user, key["key_id"]) == "AUTH_ERR"


def test_key_does_not_reveal_passwords_of_other_accounts():
    # The right password of a user without API access gets another reply than a wrong one, except here.
    data = {
        "username": "connectd_noapi",
        "full_name": "connectd_noapi",
        "group_create": True,
        "password": "right-password",
        "smb": False,
    }
    with remote_access(), enrolled_key("root") as key, create_user(data):
        for username, password in (
            ("connectd_noapi", "right-password"),
            ("connectd_noapi", "wrong-password"),
            ("", "wrong-password"),
        ):
            (reply,) = bridge([login(username, password)], HEADERS | {"X-Connectd-Key-Id": key["key_id"]})["replies"]
            assert reply["result"]["response_type"] == "AUTH_ERR"


def test_key_does_not_reveal_api_keys_of_other_accounts(user):
    def first_message(username, api_key):
        # An API key starts with its id
        message = f"n,,n={username}:{api_key.split('-')[0]},r={b64encode(b'n' * 32).decode()}"
        return ["auth.login_ex", [{"mechanism": "SCRAM", "scram_type": "CLIENT_FIRST_MESSAGE", "rfc_str": message}]]

    with (
        remote_access(),
        enrolled_key(user.username) as key,
        api_key(user.username, "connectd own") as own_key,
        api_key("root", "connectd root") as root_key,
    ):
        headers = HEADERS | {"X-Connectd-Key-Id": key["key_id"]}
        (own,) = bridge([first_message(user.username, own_key)], headers)["replies"]
        (other,) = bridge([first_message("root", root_key)], headers)["replies"]

    assert own["result"]["response_type"] == "SCRAM_RESPONSE"
    assert other["result"]["response_type"] == "AUTH_ERR"


def test_nobody_logs_in_while_remote_access_is_off(user):
    with remote_access(remote_access_enabled=False), enrolled_key(user.username) as key:
        assert login_response(user, key["key_id"]) == "AUTH_ERR"


def test_key_is_not_enrolled_over_a_remote_session(user):
    with remote_access(), enrolled_key(user.username) as key:
        _, enrolled = bridge(
            [
                login(user.username, user.password),
                ["tn_connect.enroll_key", [{"name": "remote", "public_key": client_key()["public_key"]}]],
            ],
            HEADERS | {"X-Connectd-Key-Id": key["key_id"]},
        )["replies"]

    assert enrolled["error"]["data"]["errname"] == "EPERM"


def test_revoking_a_key_closes_its_connections(user):
    # The caller's own is closed too, and the revocation still completes
    with remote_access(), enrolled_key(user.username) as key:
        result = bridge(
            [
                login(user.username, user.password),
                ["tn_connect.revoke_key", [key["key_id"]]],
                ["auth.me", []],
            ],
            HEADERS | {"X-Connectd-Key-Id": key["key_id"]},
        )
        assert key["key_id"] not in {k["key_id"] for k in call("tn_connect.enrolled_keys")}

    assert result["replies"][0]["result"]["response_type"] == "SUCCESS"
    assert 2 not in {reply["id"] for reply in result["replies"]}
    assert result["close_code"] is not None


def test_turning_remote_access_off_closes_its_connections():
    with (
        remote_access(),
        unprivileged_user(
            username="connectd_admin",
            group_name="connectd_admin",
            privilege_name="connectd_admin",
            web_shell=False,
            roles=["TRUENAS_CONNECT_WRITE"],
        ) as admin,
        enrolled_key(admin.username) as key,
    ):
        result = bridge(
            [
                login(admin.username, admin.password),
                ["tn_connect.update", [{"remote_access_enabled": False}]],
                ["auth.me", []],
            ],
            HEADERS | {"X-Connectd-Key-Id": key["key_id"]},
        )
        assert not call("tn_connect.config")["remote_access_enabled"]

    assert result["replies"][0]["result"]["response_type"] == "SUCCESS"
    assert 2 not in {reply["id"] for reply in result["replies"]}
    assert result["close_code"] is not None


@pytest.mark.parametrize(
    "headers,address,path_addr",
    [
        (HEADERS, "203.0.113.7", "198.51.100.5"),
        ({k: v for k, v in HEADERS.items() if not k.endswith("Addr")}, "0.0.0.0", None),
    ],
)
def test_login_is_audited_with_the_remote_session(headers, address, path_addr):
    with expect_audit_log(
        [
            {
                "event": "AUTHENTICATION",
                "address": address,
                "success": False,
                "service_data": {
                    "vers": {"major": 0, "minor": 1},
                    "origin": headers.get("X-Connectd-Client-Addr"),
                    "protocol": "WEBSOCKET",
                    "credentials": None,
                    "tn_connectd": {"session_id": "session-1", "key_id": "key-1", "path_addr": path_addr},
                },
            }
        ],
        include_logins=True,
    ):
        bridge([login("connectd_bridge", "invalid")], headers)


def test_client_is_rate_limited_by_key():
    call("rate.limit.cache_clear")
    boot_id = ["system.boot_id", []]
    headers = HEADERS | {"X-Connectd-Key-Id": "key-rate-limit"}

    replies = bridge([boot_id] * 20, headers)["replies"]
    assert len(replies) == 20
    assert not any("error" in reply for reply in replies)

    # A new session from another address doesn't get around it
    headers |= {"X-Connectd-Session": "session-2", "X-Connectd-Client-Addr": "203.0.113.8"}
    (reply,) = bridge([boot_id], headers)["replies"]
    assert reply["error"]["data"]["errname"] == "EBUSY"

    # Another key has a limit of its own
    (reply,) = bridge([boot_id], headers | {"X-Connectd-Key-Id": "key-other"})["replies"]
    assert "error" not in reply


def test_ui_allowlist_refuses_remote_sessions():
    # Not even with an address in the allowlist: it is only what TrueNAS Connect reported. This changes the setting
    # without reloading nginx, so other clients are not cut off.
    allowlist = ["203.0.113.0/24", "198.51.100.0/24"]
    try:
        ssh(f"midclt call system.general.update {shlex.quote(json.dumps({'ui_allowlist': allowlist}))}")
        ssh("midclt call system.general.update_ui_allowlist")
        result = bridge([["core.ping", []]])
    finally:
        ssh("midclt call system.general.update '{\"ui_allowlist\": []}'")
        ssh("midclt call system.general.update_ui_allowlist")

    assert result == {"replies": [], "close_code": 1008}
