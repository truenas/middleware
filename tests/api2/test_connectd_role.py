import json

import pytest

from middlewared.test.integration.utils import call, ssh

MIDCLT = "sudo -u truenas-connectd midclt call"


def test_role_grants_only_what_the_daemon_uses():
    role_manager = call("privilege.dump_role_manager")

    methods = {entry["resource"] for entry in role_manager["method_allowlists"]["TRUENAS_CONNECTD"]}
    assert methods == {"network.configuration.config", "tn_connect.config", "tn_connect.sign"}

    events = {entry["resource"] for entry in role_manager["event_allowlists"]["TRUENAS_CONNECTD"]}
    assert events == {"network.config", "tn_connect.config", "tn_connect.enrolled_keys"}


def test_daemon_is_logged_in_with_only_its_role():
    privilege = json.loads(ssh(f"{MIDCLT} auth.me"))["privilege"]

    assert privilege["roles"] == {"$set": ["TRUENAS_CONNECTD"]}
    assert not privilege["webui_access"]


@pytest.mark.parametrize("method", ["network.configuration.config", "tn_connect.config", "tn_connect.enrolled_keys"])
def test_daemon_may_call(method):
    ssh(f"{MIDCLT} {method}")


@pytest.mark.parametrize(
    "method",
    [
        "system.info",
        "tn_connect.get_registration_uri",
        # Private, and returns the registration credential
        "tn_connect.connectd_render_data",
    ],
)
def test_daemon_may_not_call(method):
    result = ssh(f"{MIDCLT} {method}", check=False, complete_response=True)
    assert "Not authorized" in result["stderr"]
