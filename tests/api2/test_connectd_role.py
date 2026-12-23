import json

import pytest

from middlewared.test.integration.utils import call, ssh

MIDCLT = "sudo -u truenas-connectd midclt call"


@pytest.mark.parametrize("event", ["network.config", "tn_connect.config"])
def test_daemon_may_subscribe(event):
    roles = json.loads(ssh(f"{MIDCLT} auth.me"))["privilege"]["roles"]
    event_roles = call("privilege.dump_role_manager")["event_resources"][event]

    assert set(roles) & set(event_roles)


def test_daemon_is_logged_in_with_only_its_role():
    privilege = json.loads(ssh(f"{MIDCLT} auth.me"))["privilege"]

    assert set(privilege["roles"]) == {"TRUENAS_CONNECTD", "TRUENAS_CONNECT_READ", "NETWORK_GENERAL_READ"}
    assert not privilege["webui_access"]


@pytest.mark.parametrize("method", ["network.configuration.config", "tn_connect.config"])
def test_daemon_may_call(method):
    ssh(f"{MIDCLT} {method}")


@pytest.mark.parametrize(
    "method",
    [
        "system.info",
        "tn_connect.generate_claim_token",
        # Private, and returns the registration credential
        "tn_connect.connectd_render_data",
    ],
)
def test_daemon_may_not_call(method):
    result = ssh(f"{MIDCLT} {method}", check=False, complete_response=True)
    assert "Not authorized" in result["stderr"]
