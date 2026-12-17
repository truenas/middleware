import pytest

from middlewared.service_exception import ValidationErrors
from middlewared.test.integration.assets.account import group, user
from middlewared.test.integration.utils import call


def test_shell_choices_has_no_privileges():
    with group({
        "name": "test_no_privileges",
    }) as g:
        assert "/usr/bin/cli_console" not in call("user.shell_choices", [g["id"]])


def test_shell_choices_has_privileges():
    with group({
        "name": "test_has_privileges",
    }) as g:
        privilege = call("privilege.create", {
            "name": "Test",
            "local_groups": [g["gid"]],
            "ds_groups": [],
            "roles": ["READONLY_ADMIN"],
            "web_shell": False,
        })
        try:
            choices = call("user.shell_choices", [g["id"]])
            assert "/usr/bin/cli_console" in choices
            # The TrueNAS CLI is removed.
            assert "/usr/bin/cli" not in choices
        finally:
            call("privilege.delete", privilege["id"])


@pytest.mark.parametrize("group_payload", [
    lambda g: {"group": g["id"]},
    lambda g: {"group_create": True, "groups": [g["id"]]},
])
def test_cant_create_user_with_cli_shell_without_privileges(group_payload):
    with group({
        "name": "test_no_privileges",
    }) as g:
        with pytest.raises(ValidationErrors) as ve:
            with user({
                "username": "test",
                "full_name": "Test",
                "password": "test1234",
                "shell": "/usr/bin/cli_console",
                **group_payload(g),
            }):
                pass

        assert ve.value.errors[0].attribute == "user_create.shell"


@pytest.mark.parametrize("group_payload", [
    lambda g: {"group": g["id"]},
    lambda g: {"group_create": True, "groups": [g["id"]]},
])
def test_can_create_user_with_cli_shell_with_privileges(group_payload):
    with group({
        "name": "test_no_privileges",
    }) as g:
        privilege = call("privilege.create", {
            "name": "Test",
            "local_groups": [g["gid"]],
            "ds_groups": [],
            "roles": ["READONLY_ADMIN"],
            "web_shell": False,
        })
        try:
            with user({
                "username": "test",
                "full_name": "Test",
                "password": "test1234",
                "shell": "/usr/bin/cli_console",
                **group_payload(g),
            }):
                pass
        finally:
            call("privilege.delete", privilege["id"])


@pytest.mark.parametrize("group_payload", [
    lambda g: {"group": g["id"]},
    lambda g: {"groups": [g["id"]]},
])
def test_cant_update_user_with_cli_shell_without_privileges(group_payload):
    with group({
        "name": "test_no_privileges",
    }) as g:
        with user({
            "username": "test",
            "full_name": "Test",
            "password": "test1234",
            "group_create": True,
        }) as u:
            with pytest.raises(ValidationErrors) as ve:
                call("user.update", u["id"], {
                    "shell": "/usr/bin/cli_console",
                    **group_payload(g),
                })

            assert ve.value.errors[0].attribute == "user_update.shell"


@pytest.mark.parametrize("group_payload", [
    lambda g: {"group": g["id"]},
    lambda g: {"groups": [g["id"]]},
])
def test_can_update_user_with_cli_shell_with_privileges(group_payload):
    with group({
        "name": "test_no_privileges",
    }) as g:
        privilege = call("privilege.create", {
            "name": "Test",
            "local_groups": [g["gid"]],
            "ds_groups": [],
            "roles": ["READONLY_ADMIN"],
            "web_shell": False,
        })
        try:
            with user({
                "username": "test",
                "full_name": "Test",
                "password": "test1234",
                "group_create": True,
            }) as u:
                call("user.update", u["id"], {
                    "shell": "/usr/bin/cli_console",
                    **group_payload(g),
                })
        finally:
            call("privilege.delete", privilege["id"])


@pytest.mark.parametrize("payload", [
    {"shell": "/usr/bin/cli_console", "groups": []},
    {"groups": []},
])
def test_cant_keep_cli_shell_after_leaving_privileged_group(payload):
    with group({
        "name": "test_has_privileges",
    }) as g:
        privilege = call("privilege.create", {
            "name": "Test",
            "local_groups": [g["gid"]],
            "ds_groups": [],
            "roles": ["READONLY_ADMIN"],
            "web_shell": False,
        })
        try:
            with user({
                "username": "test",
                "full_name": "Test",
                "password": "test1234",
                "group_create": True,
                "groups": [g["id"]],
                "shell": "/usr/bin/cli_console",
            }) as u:
                with pytest.raises(ValidationErrors) as ve:
                    call("user.update", u["id"], payload)

                assert ve.value.errors[0].attribute == "user_update.shell"
        finally:
            call("privilege.delete", privilege["id"])
