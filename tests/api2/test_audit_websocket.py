# -*- coding=utf-8 -*-
from unittest.mock import ANY

import pytest

from middlewared.service_exception import CallError, ValidationErrors
from middlewared.test.integration.assets.account import unprivileged_user, unprivileged_user_client, user
from middlewared.test.integration.assets.api_key import api_key
from middlewared.test.integration.assets.two_factor_auth import enabled_twofactor_auth, get_user_secret, get_2fa_totp_token
from middlewared.test.integration.utils import call, client, ssh
from middlewared.test.integration.utils.audit import expect_audit_log


@pytest.fixture(scope="module")
def job_with_pipe():
    job_id, url = call("core.download", "config.save" , [], "debug.txz")
    try:
        yield job_id
    finally:
        call("core.job_abort", job_id)


@pytest.fixture(scope="module")
def download_token(job_with_pipe):
    return call("auth.generate_token", 300, {"filename": "debug.txz", "job": job_with_pipe}, True)


@pytest.fixture(scope='function')
def sharing_admin_user(unprivileged_user_fixture):
    privilege = call('privilege.query', [['local_groups.0.group', '=', unprivileged_user_fixture.group_name]])
    assert len(privilege) > 0, 'Privilege not found'
    call('privilege.update', privilege[0]['id'], {'roles': ['SHARING_ADMIN']})

    try:
        yield unprivileged_user_fixture
    finally:
        call('privilege.update', privilege[0]['id'], {'roles': []})


def test_unauthenticated_call():
    with client(auth=None) as c:
        with expect_audit_log([
            {
                "service_data": {
                    "vers": {
                        "major": 0,
                        "minor": 1,
                    },
                    "origin": ANY,
                    "protocol": "WEBSOCKET",
                    "credentials": None,
                },
                "event": "METHOD_CALL",
                "event_data": {
                    "authenticated": False,
                    "authorized": False,
                    "method": "user.create",
                    "params": [{"username": "sergey", "full_name": "Sergey"}],
                    "description": "Create user sergey",
                },
                "success": False,
            }
        ]):
            with pytest.raises(CallError):
                c.call("user.create", {"username": "sergey", "full_name": "Sergey"})


def test_unauthorized_call():
    with unprivileged_user_client() as c:
        with expect_audit_log([
            {
                "service_data": {
                    "vers": {
                        "major": 0,
                        "minor": 1,
                    },
                    "origin": ANY,
                    "protocol": "WEBSOCKET",
                    "credentials": {
                        "credentials": "LOGIN_PASSWORD",
                        "credentials_data": {"username": ANY, "login_at": ANY, "login_id": ANY},
                    },
                },
                "event": "METHOD_CALL",
                "event_data": {
                    "authenticated": True,
                    "authorized": False,
                    "method": "user.create",
                    "params": [{"username": "sergey", "full_name": "Sergey"}],
                    "description": "Create user sergey",
                },
                "success": False,
            }
        ]):
            with pytest.raises(CallError):
                c.call("user.create", {"username": "sergey", "full_name": "Sergey"})


def test_bogus_call():
    with client() as c:
        with expect_audit_log([
            {
                "service_data": {
                    "vers": {
                        "major": 0,
                        "minor": 1,
                    },
                    "origin": ANY,
                    "protocol": "WEBSOCKET",
                    "credentials": {
                        "credentials": "LOGIN_PASSWORD",
                        "credentials_data": {"username": "root", "login_at": ANY, "login_id": ANY},
                    },
                },
                "event": "METHOD_CALL",
                "event_data": {
                    "authenticated": True,
                    "authorized": True,
                    "method": "user.create",
                    "params": [{}],
                    "description": "Create user",
                },
                "success": False,
            }
        ]):
            with pytest.raises(ValidationErrors):
                c.call("user.create", {})


def test_invalid_call():
    with client() as c:
        with expect_audit_log([
            {
                "service_data": {
                    "vers": {
                        "major": 0,
                        "minor": 1,
                    },
                    "origin": ANY,
                    "protocol": "WEBSOCKET",
                    "credentials": {
                        "credentials": "LOGIN_PASSWORD",
                        "credentials_data": {"username": "root", "login_at": ANY, "login_id": ANY},
                    },
                },
                "event": "METHOD_CALL",
                "event_data": {
                    "authenticated": True,
                    "authorized": True,
                    "method": "user.create",
                    "params": [{"username": "sergey", "password": "********"}],
                    "description": "Create user sergey",
                },
                "success": False,
            }
        ]):
            with pytest.raises(ValidationErrors):
                c.call("user.create", {"username": "sergey", "password": "password"})


def test_typo_in_secret_credential_name():
    with client() as c:
        with expect_audit_log([
            {
                "service_data": {
                    "vers": {
                        "major": 0,
                        "minor": 1,
                    },
                    "origin": ANY,
                    "protocol": "WEBSOCKET",
                    "credentials": {
                        "credentials": "LOGIN_PASSWORD",
                        "credentials_data": {"username": "root", "login_at": ANY, "login_id": ANY},
                    },
                },
                "event": "METHOD_CALL",
                "event_data": {
                    "authenticated": True,
                    "authorized": True,
                    "method": "user.create",
                    "params": [{"username": "sergey"}],
                    "description": "Create user sergey",
                },
                "success": False,
            }
        ]):
            with pytest.raises(ValidationErrors):
                c.call("user.create", {"username": "sergey", "passwrod": "password"})


def test_valid_call():
    with expect_audit_log([
        {
            "service_data": {
                "vers": {
                    "major": 0,
                    "minor": 1,
                },
                "origin": ANY,
                "protocol": "WEBSOCKET",
                "credentials": {
                    "credentials": "LOGIN_PASSWORD",
                    "credentials_data": {"username": "root", "login_at": ANY, "login_id": ANY},
                },
            },
            "event": "METHOD_CALL",
            "event_data": {
                "authenticated": True,
                "authorized": True,
                "method": "user.create",
                "params": [
                    {
                        "username": "sergey",
                        "full_name": "Sergey",
                        "group_create": True,
                        "password": "********",
                        "home_create": True,
                    }
                ],
                "description": "Create user sergey",
            },
            "success": True,
        },
        {},
    ]):
        with user({
            "username": "sergey",
            "full_name": "Sergey",
            "group_create": True,
            "password": "password",
        }):
            pass


def test_password_login():
    with expect_audit_log([
        {
            "service_data": {
                "vers": {
                    "major": 0,
                    "minor": 1,
                },
                "origin": ANY,
                "protocol": "WEBSOCKET",
                "credentials": {
                    "credentials": "LOGIN_PASSWORD",
                    "credentials_data": {"username": "root", "login_at": ANY, "login_id": ANY},
                },
            },
            "event": "AUTHENTICATION",
            "event_data": {
                "credentials": {
                    "credentials": "LOGIN_PASSWORD",
                    "credentials_data": {"username": "root", "login_at": ANY, "login_id": ANY},
                },
                "error": None,
            },
            "success": True,
        },
        {
            "service_data": {
                "vers": {
                    "major": 0,
                    "minor": 1,
                },
                "origin": ANY,
                "protocol": "WEBSOCKET",
                "credentials": {
                    "credentials": "LOGIN_PASSWORD",
                    "credentials_data": {"username": "root", "login_at": ANY, "login_id": ANY},
                },
            },
            "event": "LOGOUT",
            "event_data": {
                "credentials": {
                    "credentials": "LOGIN_PASSWORD",
                    "credentials_data": {"username": "root", "login_at": ANY, "login_id": ANY},
                },
            },
            "success": True,
        }
    ], include_logins=True):
        with client():
            pass


def test_password_login_failed():
    with expect_audit_log([
        {
            "event": "AUTHENTICATION",
            "event_data": {
                "credentials": {
                    "credentials": "LOGIN_PASSWORD",
                    "credentials_data": {"username": "invalid"},
                },
                "error": "invalid: user does not exist",
            },
            "success": False,
        }
    ], include_logins=True):
        with client(auth=("invalid", ""), auth_required=False):
            pass


def test_login_ex_denied():
    """A local user with valid credentials but no TrueNAS privilege receives DENIED."""
    password = "test1234"
    with user({
        "username": "noapiuser",
        "full_name": "No API Access User",
        "group_create": True,
        "password": password,
    }) as u:
        with client(auth=None) as c:
            with expect_audit_log([
                {
                    "event": "AUTHENTICATION",
                    "event_data": {
                        "credentials": {
                            "credentials": "LOGIN_PASSWORD",
                            "credentials_data": {"username": u["username"]},
                        },
                        "error": "User lacks API access.",
                    },
                    "success": False,
                }
            ], include_logins=True):
                resp = c.call("auth.login_ex", {
                    "mechanism": "PASSWORD_PLAIN",
                    "username": u["username"],
                    "password": password,
                })
                assert resp["response_type"] == "DENIED"


def test_login_ex_2fa_abandoned(sharing_admin_user):
    """After OTP_REQUIRED, sending a non-OTP mechanism logs a LOGIN_TWOFACTOR
    abandonment audit entry and restarts the auth flow."""
    with enabled_twofactor_auth():
        call("user.renew_2fa_secret", sharing_admin_user.username, {"interval": 60})

        with client(auth=None) as c:
            resp = c.call("auth.login_ex", {
                "mechanism": "PASSWORD_PLAIN",
                "username": sharing_admin_user.username,
                "password": sharing_admin_user.password,
            })
            assert resp["response_type"] == "OTP_REQUIRED"

            with expect_audit_log([
                {
                    "event": "AUTHENTICATION",
                    "event_data": {
                        "credentials": {
                            "credentials": "LOGIN_TWOFACTOR",
                            "credentials_data": {
                                "username": sharing_admin_user.username,
                            },
                        },
                        "error": (
                            "Abandoning login attempt after being presented with "
                            "requirement for second factor for authentication."
                        ),
                    },
                    "success": False,
                }
            ], include_logins=True):
                # Sending PASSWORD_PLAIN while OTP is pending triggers abandonment
                # and restarts the flow, so the response is OTP_REQUIRED again.
                resp = c.call("auth.login_ex", {
                    "mechanism": "PASSWORD_PLAIN",
                    "username": sharing_admin_user.username,
                    "password": sharing_admin_user.password,
                })
                assert resp["response_type"] == "OTP_REQUIRED"


def test_login_ex_expired_api_key():
    """An API key with a past expiry returns EXPIRED and logs an audit entry."""
    with api_key() as key_str:
        key_id = int(key_str.split("-")[0])
        # Bypass the future-only validation by writing the expiry directly to
        # the datastore (epoch = 1970-01-01, unambiguously in the past).
        call("datastore.update", "account.api_key", key_id, {"expiry": 1})
        # Regenerate the PAM keyring so pam sees the past expiry
        # and returns PAM_AUTHINFO_UNAVAIL on the next auth attempt.
        call("etc.generate", "pam")

        with client(auth=None) as c:
            with expect_audit_log([
                {
                    "event": "AUTHENTICATION",
                    "event_data": {
                        "credentials": {
                            "credentials": "API_KEY",
                            "credentials_data": {"username": "root", "api_key": ANY},
                        },
                        "error": "Api key is expired",
                    },
                    "success": False,
                }
            ], include_logins=True):
                resp = c.call("auth.login_ex", {
                    "mechanism": "API_KEY_PLAIN",
                    "username": "root",
                    "api_key": key_str,
                })
                assert resp["response_type"] == "EXPIRED"


def test_token_login():
    token = call("auth.generate_token", 300, {}, True)

    with client(auth=None) as c:
        with expect_audit_log([
            {
                "event": "AUTHENTICATION",
                "event_data": {
                    "credentials": {
                        "credentials": "TOKEN",
                        "credentials_data": {
                            "parent": {
                                "credentials": "LOGIN_PASSWORD",
                                "credentials_data": {"username": "root", "login_at": ANY, "login_id": ANY},
                            },
                            "login_id": ANY,
                            "username": "root",
                        },
                    },
                    "error": None,
                },
                "success": True,
            }
        ], include_logins=True):
            assert c.call("auth.login_with_token", token)


def test_token_login_failed():
    with client(auth=None) as c:
        with expect_audit_log([
            {
                "event": "AUTHENTICATION",
                "event_data": {
                    "credentials": {
                        "credentials": "TOKEN",
                        "credentials_data": {
                            "token": "invalid_token",
                        },
                    },
                    "error": "Invalid token",
                },
                "success": False,
            }
        ], include_logins=True):
            c.call("auth.login_with_token", "invalid_token")


def test_token_attributes_login_failed(download_token):
    with client(auth=None) as c:
        with expect_audit_log([
            {
                "event": "AUTHENTICATION",
                "event_data": {
                    "credentials": {
                        "credentials": "TOKEN",
                        "credentials_data": {
                            "token": download_token,
                        },
                    },
                    "error": "Bad token",
                },
                "success": False,
            }
        ], include_logins=True):
            c.call("auth.login_with_token", download_token)


def test_api_key_login():
    with api_key() as key:
        with client(auth=None) as c:
            with expect_audit_log([
                {
                    "event": "AUTHENTICATION",
                    "event_data": {
                        "credentials": {
                            "credentials": "API_KEY",
                            "credentials_data": {
                                "username": "root",
                                "login_at": ANY,
                                "login_id": ANY,
                                "api_key": {"id": ANY, "name": ANY},
                            },
                        },
                        "error": None,
                    },
                    "success": True,
                }
            ], include_logins=True):
                assert c.call("auth.login_with_api_key", key)


def test_api_key_login_failed():
    with client(auth=None) as c:
        with expect_audit_log([
            {
                "event": "AUTHENTICATION",
                "event_data": {
                    "credentials": {
                        "credentials": "API_KEY",
                        "credentials_data": {
                            "api_key": "invalid_api_key",
                            "username": None
                        },
                    },
                    "error": "Invalid API key",
                },
                "success": False,
            }
        ], include_logins=True):
            c.call("auth.login_with_api_key", "invalid_api_key")


def test_api_key_login_owner_deleted():
    with unprivileged_user(
        username="apikeyorphan",
        group_name="apikeyorphan_group",
        privilege_name="apikeyorphan_privilege",
        web_shell=False,
        roles=["READONLY_ADMIN"],
    ):
        with api_key("apikeyorphan") as key:
            call("user.delete", call("user.query", [["username", "=", "apikeyorphan"]], {"get": True})["id"])

            with client(auth=None) as c:
                with expect_audit_log([
                    {
                        "event": "AUTHENTICATION",
                        "event_data": {
                            "credentials": {
                                "credentials": "API_KEY",
                                "credentials_data": {
                                    "api_key": ANY,
                                    "username": None
                                },
                            },
                            "error": "Invalid API key",
                        },
                        "success": False,
                    }
                ], include_logins=True):
                    assert c.call("auth.login_with_api_key", key) is False


def test_2fa_login(sharing_admin_user):
    user_obj_id = call('user.query', [['username', '=', sharing_admin_user.username]], {'get': True})['id']

    with enabled_twofactor_auth():
        call('user.renew_2fa_secret', sharing_admin_user.username, {'interval': 60})
        secret = get_user_secret(user_obj_id)

        with client(auth=None) as c:
            resp = c.call('auth.login_ex', {
                'mechanism': 'PASSWORD_PLAIN',
                'username': sharing_admin_user.username,
                'password': sharing_admin_user.password
            })
            assert resp['response_type'] == 'OTP_REQUIRED'
            assert resp['username'] == sharing_admin_user.username

            with expect_audit_log([
                {
                    "event": "AUTHENTICATION",
                    "event_data": {
                        "credentials": {
                            "credentials": "LOGIN_TWOFACTOR",
                            "credentials_data": {
                                "username": sharing_admin_user.username,
                            },
                        },
                        "error": "One-time token validation failed: [PAM_AUTH_ERR]: pam_authenticate() failed",
                    },
                    "success": False,
                }
            ], include_logins=True):
                resp = c.call('auth.login_ex', {
                    'mechanism': 'OTP_TOKEN',
                    'otp_token': 'canary'
                })
                assert resp['response_type'] == 'AUTH_ERR'


@pytest.mark.parametrize('logfile', ('/var/log/messages', '/var/log/syslog'))
def test_check_syslog_leak(logfile):
    entries = ssh(f'grep @cee {logfile}', check=False)
    assert '@cee' not in entries
