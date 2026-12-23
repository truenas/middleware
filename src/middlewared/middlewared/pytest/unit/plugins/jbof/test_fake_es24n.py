"""truenas_pyenclosure against the fake ES24N, in-process.

The fake serves real HTTPS on 127.0.0.1, so everything but the port of the connection is the same as with a real shelf.
The tests change the shelf through its model. See ``test/integration/fake_servers/es24n/README.md``.
"""

import base64
import json

import pytest
from truenas_pyenclosure.errors import LoginError
from truenas_pyenclosure.jbof import open_jbof
from truenas_pyenclosure.redfish import RedfishClient

from middlewared.test.integration.fake_servers.es24n.model import DEFAULT_PASSWORD, Shelf
from middlewared.test.integration.fake_servers.es24n.server import FakeES24N

SESSIONS = "/redfish/v1/SessionService/Sessions"


@pytest.fixture
def fake():
    with FakeES24N(Shelf(drives=3)) as fake:
        yield fake


def open_fake(fake, iom=0, password=None):
    return open_jbof([fake.mgmt_ips[iom]], "Admin", password or fake.shelf.password)


def test_service_root_needs_no_login(fake):
    client = RedfishClient(address=fake.mgmt_ips[1], user="Admin", password="wrong")
    assert client.get("/redfish/v1")["UUID"] == fake.shelf.uuid
    with pytest.raises(LoginError):
        client.get("/redfish/v1/Chassis")


def test_wrong_password_is_rejected(fake):
    with pytest.raises(LoginError):
        open_fake(fake, password="wrong").read()


def test_session_login_and_logout(fake):
    body = json.dumps({"UserName": "Admin", "Password": fake.shelf.password}).encode()
    response = fake.service.handle("IOM1", "POST", SESSIONS, {}, body)
    assert (response.status, len(fake.shelf.sessions)) == (201, 1)
    headers = {"X-Auth-Token": response.headers["X-Auth-Token"]}
    assert fake.service.handle("IOM1", "GET", "/redfish/v1/Chassis", headers).status == 200
    assert fake.service.handle("IOM1", "DELETE", response.headers["Location"], headers).status == 200
    assert not fake.shelf.sessions
    wrong = json.dumps({"UserName": "Admin", "Password": "wrong"}).encode()
    assert fake.service.handle("IOM1", "POST", SESSIONS, {}, wrong).status == 401


def test_each_iom_lists_itself_first(fake):
    first, second = [iom.mgmt.address for iom in fake.shelf.ioms]
    assert open_fake(fake, 0).management_addresses() == (first, second)
    assert open_fake(fake, 1).management_addresses() == (second, first)


def test_configure_fabric_interfaces(fake):
    shelf = open_fake(fake)
    ports = shelf.ports()
    assert [(port.link_is_up, port.addresses) for port in ports] == [(True, ())] * 4

    for index, port in enumerate(ports):
        shelf.set_port(port.name, address=f"169.254.20.{4 * index + 1}", netmask="255.255.255.252", mtu=5000)

    port = fake.shelf.iom("IOM1").ports[0]
    assert (port.address, port.netmask, port.mtu, port.dhcp) == ("169.254.20.1", "255.255.255.252", 5000, False)
    addresses = [port.addresses for port in shelf.ports()]
    assert addresses == [("169.254.20.1",), ("169.254.20.5",), ("169.254.20.9",), ("169.254.20.13",)]


def test_unplugged_port_is_link_down(fake):
    fake.shelf.set_cabled(False, iom="IOM2", port=2)
    assert {port.name: port.link_is_up for port in open_fake(fake).ports()} == {
        "IOM1/Ethernet1": True,
        "IOM1/Ethernet2": True,
        "IOM2/Ethernet1": True,
        "IOM2/Ethernet2": False,
    }


def test_drive_listing_reports_nqns(fake):
    assert open_fake(fake).drive_names() == {n: fake.shelf.nqn(n) for n in (1, 2, 3)}


def test_drive_reset(fake):
    shelf = open_fake(fake)
    shelf.set_drive_power(2, on=False)
    assert not fake.shelf.slot(2).drive.powered
    shelf.set_drive_power(2, on=True)
    assert fake.shelf.slot(2).drive.powered


def test_fabric_card_reset(fake):
    open_fake(fake).restart_data_path()
    assert [iom.fabric_card_resets for iom in fake.shelf.ioms] == [["GracefulRestart"]] * 2


def test_reset_changes_uuid_and_restores_default_password(fake):
    fake.shelf.set_password("changed-password")
    old_uuid = fake.shelf.uuid
    fake.shelf.reset()

    with pytest.raises(LoginError):
        open_fake(fake, password="changed-password").read()
    assert open_fake(fake, password=DEFAULT_PASSWORD).read().identifier not in (old_uuid, None)


def test_replace_changes_serial_and_nqns(fake):
    old_nqn = fake.shelf.nqn(1)
    fake.shelf.replace(password="new-password")
    assert open_fake(fake, password="new-password").drive_names()[1] == fake.shelf.nqn(1) != old_nqn


def test_unmodelled_request_is_recorded(fake):
    login = base64.b64encode(f"Admin:{fake.shelf.password}".encode()).decode()
    path = "/redfish/v1/Chassis/2U24/Assembly"
    assert fake.service.handle("IOM1", "GET", path, {"Authorization": f"Basic {login}"}).status == 404
    assert fake.shelf.unhandled[-1][2] == path
