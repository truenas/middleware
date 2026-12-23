"""Middleware's Redfish clients and ES24N enclosure mapping against the fake ES24N, in-process.

The fake serves real HTTPS on 127.0.0.1, so ``RedfishClient`` (requests) and ``AsyncRedfishClient``
(aiohttp) run unmodified. The tests change the shelf through its model. See
``test/integration/fake_servers/es24n/README.md``.
"""

import contextlib

import pytest

from middlewared.plugins.enclosure_ import jbof_enclosures
from middlewared.plugins.enclosure_.jbof import es24n
from middlewared.plugins.jbof.redfish import AsyncRedfishClient, InvalidCredentialsError, RedfishClient
from middlewared.plugins.jbof.redfish.client import AuthMethod
from middlewared.test.integration.fake_servers.es24n.model import DEFAULT_PASSWORD, Shelf
from middlewared.test.integration.fake_servers.es24n.server import FakeES24N


@pytest.fixture
def fake():
    RedfishClient.setup()
    with FakeES24N(Shelf(drives=3)) as fake:
        yield fake


def client(fake, iom=0, authtype=AuthMethod.BASIC, password=None):
    return RedfishClient(fake.urls[iom], "Admin", password or fake.shelf.password, authtype)


def jbof_row(fake):
    ip1, ip2 = fake.mgmt_ips
    return {
        "uuid": fake.shelf.uuid,
        "mgmt_ip1": ip1,
        "mgmt_ip2": ip2,
        "mgmt_username": "Admin",
        "mgmt_password": fake.shelf.password,
    }


@contextlib.asynccontextmanager
async def async_client(fake):
    rclient = await AsyncRedfishClient.cache_get(fake.shelf.uuid, [jbof_row(fake)])
    try:
        yield rclient
    finally:
        await rclient.close()
        AsyncRedfishClient.cache_unset(fake.shelf.uuid)


def test_service_root_needs_no_login(fake):
    assert RedfishClient.is_redfish(fake.mgmt_ips[0])
    assert RedfishClient(fake.urls[1]).uuid == fake.shelf.uuid


@pytest.mark.parametrize("authtype", [AuthMethod.BASIC, AuthMethod.SESSION])
def test_wrong_password_is_rejected(fake, authtype):
    with pytest.raises(InvalidCredentialsError):
        client(fake, authtype=authtype, password="wrong")


def test_session_login_and_logout(fake):
    redfish = client(fake, authtype=AuthMethod.SESSION)
    assert len(fake.shelf.sessions) == 1
    assert redfish.chassis()
    redfish.logout()
    assert not fake.shelf.sessions


def test_each_iom_lists_itself_first(fake):
    assert list(client(fake, 0).managers()) == ["IOM1", "IOM2"]
    assert list(client(fake, 1).managers()) == ["IOM2", "IOM1"]
    assert client(fake).mgmt_ips() == [iom.mgmt.address for iom in fake.shelf.ioms]


def test_configure_fabric_interfaces(fake):
    redfish = client(fake)
    uris = redfish.fabric_ethernet_interfaces()
    assert len(uris) == 4
    assert {redfish.link_status(uri) for uri in uris} == {"LinkUp"}

    for index, uri in enumerate(uris):
        assert redfish.configure_fabric_interface(
            uri, f"169.254.20.{4 * index + 1}", "255.255.255.252", mtusize=5000
        ).ok

    port = fake.shelf.iom("IOM1").ports[0]
    assert (port.address, port.netmask, port.mtu, port.dhcp) == ("169.254.20.1", "255.255.255.252", 5000, False)
    addresses = {a["Address"] for uri in uris for a in redfish.get_uri(uri, False)["IPv4Addresses"]}
    assert addresses == {"169.254.20.1", "169.254.20.5", "169.254.20.9", "169.254.20.13"}


def test_unplugged_port_is_link_down(fake):
    fake.shelf.set_cabled(False, iom="IOM2", port=2)
    redfish = client(fake)
    status = {
        uri.split("/")[4] + uri.split("/")[-3]: redfish.link_status(uri) for uri in redfish.fabric_ethernet_interfaces()
    }
    assert status == {
        "IOM1Ethernet1": "LinkUp",
        "IOM1Ethernet2": "LinkUp",
        "IOM2Ethernet1": "LinkUp",
        "IOM2Ethernet2": "LinkDown",
    }


def test_drive_listing_reports_nqns(fake):
    drives = client(fake).get_uri("/redfish/v1/Chassis/2U24/Drives?$expand=.")["Members"]
    enabled = {
        d["Id"]: d["Links"]["Endpoints"][0]["@odata.id"].rsplit("/", 1)[-1]
        for d in drives
        if d["Status"]["State"] == "Enabled"
    }
    assert enabled == {str(n): fake.shelf.nqn(n) for n in (1, 2, 3)}


def test_drive_reset(fake):
    redfish = client(fake)
    uri = "/redfish/v1/Chassis/2U24/Drives/2/Actions/Drive.Reset"
    assert redfish.post(uri, data={"ResetType": "ForceOff"}).ok
    assert not fake.shelf.slot(2).drive.powered
    assert redfish.post(uri, data={"ResetType": "On"}).ok
    assert fake.shelf.slot(2).drive.powered


def test_fabric_card_reset(fake):
    uri = "/redfish/v1/Chassis/IOM2/NetworkAdapters/1/Actions/Oem/VikingEnterpriseSolutions.Reset"
    assert client(fake).post(uri, data={"ResetType": "GracefulRestart"}).ok
    assert fake.shelf.iom("IOM2").fabric_card_resets == ["GracefulRestart"]


def test_reset_changes_uuid_and_restores_default_password(fake):
    fake.shelf.set_password("changed-password")
    old_uuid = fake.shelf.uuid
    fake.shelf.reset()

    assert RedfishClient(fake.urls[0]).uuid not in (old_uuid, None)
    with pytest.raises(InvalidCredentialsError):
        client(fake, password="changed-password")
    client(fake, password=DEFAULT_PASSWORD)


def test_replace_changes_serial_and_nqns(fake):
    old_nqn = fake.shelf.nqn(1)
    fake.shelf.replace(password="new-password")
    drives = client(fake, password="new-password").get_uri("/redfish/v1/Chassis/2U24/Drives?$expand=.")["Members"]
    nqn = drives[0]["Links"]["Endpoints"][0]["@odata.id"].rsplit("/", 1)[-1]
    assert nqn == fake.shelf.nqn(1) != old_nqn


def test_unmodelled_request_is_recorded(fake):
    assert client(fake).get("/redfish/v1/Chassis/2U24/Assembly").status_code == 404
    assert fake.shelf.unhandled[-1][2] == "/redfish/v1/Chassis/2U24/Assembly"


@pytest.mark.asyncio
async def test_map_es24n(fake, monkeypatch):
    shelf = fake.shelf
    monkeypatch.setattr(
        es24n,
        "get_sys_class_nvme",
        lambda: {
            "nvme5": {"serial": shelf.slot(2).drive.serial, "transport_protocol": "rdma", "namespaces": ["nvme5n1"]},
        },
    )
    shelf.slot(3).identify = True

    async with async_client(fake) as rclient:
        model, uri = await es24n.is_this_an_es24n(rclient)
        assert (model, uri) == ("ES24N", "/redfish/v1/Chassis/2U24")
        [enclosure] = await es24n.map_es24n(model, shelf.uuid, rclient, uri)

    assert enclosure["id"] == shelf.uuid
    slots = {e["original"]["slot"]: e for e in enclosure["elements"]["Array Device Slot"].values()}
    assert len(slots) == 24
    assert slots[2]["dev"] == "nvme5n1"
    assert slots[1]["dev"] is None  # present on the shelf, but not connected to this host
    assert slots[1]["status"] == "Not installed"
    assert slots[3]["drive_bay_light_status"] == "ON"
    assert slots[4]["drive_bay_light_status"] == "OFF"
    assert {"Power Supply", "Cooling", "Temperature Sensors", "Voltage Sensor"} <= enclosure["elements"].keys()
    assert not shelf.unhandled


@pytest.mark.asyncio
async def test_set_slot_status(fake):
    async with async_client(fake):
        await jbof_enclosures.set_slot_status(fake.shelf.uuid, 7, "IDENTIFY")
        assert fake.shelf.slot(7).identify
        await jbof_enclosures.set_slot_status(fake.shelf.uuid, 7, "CLEAR")
        assert not fake.shelf.slot(7).identify
