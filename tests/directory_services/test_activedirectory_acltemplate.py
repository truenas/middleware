from contextlib import contextmanager

import pytest

from middlewared.test.integration.assets.directory_service import directoryservice
from middlewared.test.integration.utils import call


@pytest.fixture(scope="module")
def domain_gids():
    with directoryservice("ACTIVEDIRECTORY", retrieve_user=False) as ad:
        workgroup = ad["domain_info"]["domain_controller"]["pre-win2k_domain"]
        domain_users = call("group.get_group_obj", {"groupname": f"{workgroup}\\domain users"})
        domain_admins = call("group.get_group_obj", {"groupname": f"{workgroup}\\domain admins"})
        yield {"users": domain_users["gr_gid"], "admins": domain_admins["gr_gid"]}


@contextmanager
def template_with_builtins(name, acltype, acl):
    template = call("filesystem.acltemplate.create", {"name": name, "acltype": acltype, "acl": acl})
    try:
        yield call(
            "filesystem.acltemplate.by_path",
            {
                "query-filters": [["name", "=", name]],
                "format-options": {"ensure_builtins": True},
            },
        )[0]
    finally:
        call("filesystem.acltemplate.delete", template["id"])


def test_nfs4_template_gets_domain_groups(domain_gids):
    acl = [
        {"tag": "owner@", "id": -1, "type": "ALLOW", "perms": {"BASIC": "FULL_CONTROL"}, "flags": {"BASIC": "INHERIT"}}
    ]
    with template_with_builtins("AD_NFS4_TEST", "NFS4", acl) as template:
        assert [(ace["tag"], ace["id"], ace["perms"]) for ace in template["acl"]] == [
            ("owner@", -1, {"BASIC": "FULL_CONTROL"}),
            ("GROUP", 545, {"BASIC": "MODIFY"}),
            ("GROUP", 544, {"BASIC": "FULL_CONTROL"}),
            ("GROUP", domain_gids["users"], {"BASIC": "MODIFY"}),
            ("GROUP", domain_gids["admins"], {"BASIC": "FULL_CONTROL"}),
        ]


def test_nfs4_template_without_builtin_users_skips_domain_users(domain_gids):
    acl = [
        {"tag": "GROUP", "id": 544, "type": "ALLOW", "perms": {"BASIC": "FULL_CONTROL"}, "flags": {"BASIC": "INHERIT"}}
    ]
    with template_with_builtins("AD_NFS4_ADMINS_TEST", "NFS4", acl) as template:
        assert [(ace["tag"], ace["id"], ace["perms"]) for ace in template["acl"]] == [
            ("GROUP", 544, {"BASIC": "FULL_CONTROL"}),
            ("GROUP", domain_gids["admins"], {"BASIC": "FULL_CONTROL"}),
        ]


def test_posix_template_without_builtin_users_skips_domain_users(domain_gids):
    all_perms = {"READ": True, "WRITE": True, "EXECUTE": True}
    acl = [
        {"tag": "USER_OBJ", "id": -1, "perms": all_perms, "default": False},
        {"tag": "GROUP_OBJ", "id": -1, "perms": all_perms, "default": False},
        {"tag": "OTHER", "id": -1, "perms": all_perms, "default": False},
        {"tag": "GROUP", "id": 544, "perms": all_perms, "default": False},
        {"tag": "MASK", "id": -1, "perms": all_perms, "default": False},
    ]
    with template_with_builtins("AD_POSIX_ADMINS_TEST", "POSIX1E", acl) as template:
        assert [(ace["tag"], ace["id"], ace["default"]) for ace in template["acl"]] == [
            ("USER_OBJ", -1, False),
            ("GROUP_OBJ", -1, False),
            ("OTHER", -1, False),
            ("GROUP", 544, False),
            ("MASK", -1, False),
            ("GROUP", domain_gids["admins"], False),
            ("GROUP", domain_gids["admins"], True),
            ("MASK", -1, True),
        ]
