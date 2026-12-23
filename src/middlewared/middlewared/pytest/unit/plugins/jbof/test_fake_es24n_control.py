"""The fake ES24N's test control endpoint (``fake_servers/es24n/control.py``), over real HTTP."""

import json
import urllib.error
import urllib.request

import pytest
from truenas_pyenclosure.errors import LoginError
from truenas_pyenclosure.jbof import open_jbof

from middlewared.test.integration.fake_servers.es24n.control import ControlServer
from middlewared.test.integration.fake_servers.es24n.model import DEFAULT_PASSWORD, Shelf
from middlewared.test.integration.fake_servers.es24n.server import FakeES24N


@pytest.fixture
def fake():
    shelf = Shelf(drives=2, password="set-by-test")
    with FakeES24N(shelf) as fake, ControlServer(shelf, ("127.0.0.1", 0)) as control:
        fake.control_url = control.url
        yield fake


def read(fake, password):
    """Read the shelf as middleware does."""
    return open_jbof(fake.mgmt_ips[:1], "Admin", password).read()


def control(fake, method, path, data=None):
    body = None if data is None else json.dumps(data).encode()
    request = urllib.request.Request(f"{fake.control_url}{path}", data=body, method=method)
    try:
        with urllib.request.urlopen(request) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_state_reports_shelf(fake):
    status, state = control(fake, "GET", "/state")
    assert status == 200
    assert state["uuid"] == fake.shelf.uuid
    assert state["serial"] == fake.shelf.serial
    assert state["password"] == "set-by-test"
    assert set(state["slots"]) == {"1", "2"}
    assert state["slots"]["1"]["nqn"] == fake.shelf.nqn(1)
    assert set(state["ioms"]) == {"IOM1", "IOM2"}
    assert state["ioms"]["IOM1"]["ports"]["1"]["dhcp"] is True


def test_reset_changes_uuid_and_password_and_notifies(fake):
    changes = []
    fake.shelf.listeners.append(changes.append)
    old_uuid, old_serial = fake.shelf.uuid, fake.shelf.serial
    port = fake.shelf.iom("IOM1").ports[0]
    port.dhcp, port.address = False, "169.254.20.1"

    status, state = control(fake, "POST", "/reset")

    assert status == 200
    assert state["uuid"] != old_uuid
    assert state["serial"] == old_serial
    assert state["password"] == DEFAULT_PASSWORD
    assert state["ioms"]["IOM1"]["ports"]["1"]["dhcp"] is True
    assert changes == [fake.shelf]
    # Middleware sees the new identity and loses its credentials.
    with pytest.raises(LoginError):
        read(fake, "set-by-test")
    assert read(fake, DEFAULT_PASSWORD).identifier == state["uuid"]


def test_replace_changes_serial_and_nqns(fake):
    status, state = control(fake, "POST", "/replace", {"serial": "FAKE000000777A0A", "password": "other"})
    assert status == 200
    assert state["serial"] == "FAKE000000777A0A"
    assert state["password"] == "other"
    assert state["slots"]["1"]["nqn"].endswith(".fake000000777a0a.01")


def test_drives(fake):
    assert control(fake, "POST", "/drives/remove", {"slot": 2})[0] == 200
    status, state = control(fake, "POST", "/drives/insert", {"slot": 5, "serial": "NEWDRIVE"})
    assert status == 200
    assert set(state["slots"]) == {"1", "5"}
    assert state["slots"]["5"]["serial"] == "NEWDRIVE"
    status, state = control(fake, "POST", "/drives/power", {"slot": 1, "on": False})
    assert state["slots"]["1"]["powered"] is False


@pytest.mark.parametrize(
    "method,path,data,expected",
    [
        ("GET", "/nothing", None, 404),
        ("POST", "/drives/insert", {"slot": 1}, 409),
        ("POST", "/drives/power", {"slot": 3, "on": True}, 409),
        ("POST", "/drives/remove", {"slot": 25}, 400),
        ("POST", "/drives/remove", {"slot": True}, 400),
        ("POST", "/password", {}, 400),
        ("POST", "/replace", {"colour": "red"}, 400),
    ],
)
def test_rejects_bad_requests(fake, method, path, data, expected):
    changes = []
    fake.shelf.listeners.append(changes.append)
    status, body = control(fake, method, path, data)
    assert status == expected
    assert "error" in body
    assert changes == []


def test_requests_lists_redfish_traffic(fake):
    read(fake, "set-by-test")
    status, body = control(fake, "GET", "/requests")
    assert status == 200
    assert ["IOM1", "GET", "/redfish/v1", 200] in body["requests"]
    assert body["unhandled"] == []


def test_failed_apply_is_reported(fake):
    def fail(shelf):
        raise RuntimeError("ip addr add: invalid prefix")

    fake.shelf.listeners.append(fail)
    status, body = control(fake, "POST", "/expire_sessions")
    assert status == 500
    assert "ip addr add: invalid prefix" in body["error"]
    # The Redfish service still answers, as a real shelf would.
    assert read(fake, "set-by-test").identifier == fake.shelf.uuid


def test_identities_differ_between_shelves_and_generations():
    # Shelves in separate VMs are told their numbers; nothing else tells their identities apart.
    first, second = Shelf(number=9001), Shelf(number=9002)
    seen = {(first.serial, first.uuid), (second.serial, second.uuid)}
    for shelf in (first, second):
        shelf.reset()
        seen.add((shelf.serial, shelf.uuid))
        shelf.replace()
        seen.add((shelf.serial, shelf.uuid))
    assert len(seen) == 6
    assert len({serial for serial, _ in seen}) == 4
    assert all(len(serial) == 16 for serial, _ in seen)


def test_automatic_numbers_skip_explicit_ones():
    explicit = Shelf(number=Shelf().number + 1)
    assert Shelf().number != explicit.number
