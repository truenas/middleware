"""``jbof.create``, ``jbof.update`` and ``jbof.delete`` with truenas_pyenclosure against the fake ES24N."""

import pytest

from middlewared.plugins.jbof.functions import read_ports
from middlewared.pytest.unit.plugins.jbof.fake_jbof import SITE_PASSWORD, Jbofs, row_for
from middlewared.service import CallError, ValidationErrors

pytestmark = pytest.mark.usefixtures("sleep")
# Nothing listens here. The address is local, so the answer comes at once.
DEAD_IP = "127.0.0.1:1"
NEW_PASSWORD = "changed-on-the-shelf"


@pytest.fixture
def jbofs():
    """No JBOF yet, and one link that is connected to the first port of the shelf that is added first."""
    jbofs = Jbofs()
    jbofs.cables["", "mlx5_0"] = "169.254.20.1"
    return jbofs


async def create_errors(jbofs, fake, **changes):
    """Return what ``jbof.create`` says is wrong, as {field: message}. Nothing must be stored or changed."""
    with pytest.raises(ValidationErrors) as e:
        await jbofs.create(fake, **changes)
    assert jbofs.rows == {}
    assert all(port.dhcp for iom in fake.shelf.ioms for port in iom.ports)
    return {error.attribute.removeprefix("jbof_create."): error.errmsg for error in e.value.errors}


@pytest.mark.asyncio
async def test_create(jbofs, fake, monkeypatch):
    # The mgmt IPs that the shelf reports have no port, and the fake needs one.
    for iom, address in zip(fake.shelf.ioms, fake.mgmt_ips):
        iom.mgmt.address = address
    entry = await jbofs.create(fake)
    assert entry == row_for(fake)
    # The host's end of the link that works, and the shelf's end of all links.
    assert [(link["ifname"], link["address"]) for link in jbofs.links] == [("mlx5_0", "169.254.20.2")]
    ports = [(port.address, port.netmask, port.mtu, port.dhcp) for iom in fake.shelf.ioms for port in iom.ports]
    assert ports == [(f"169.254.20.{4 * i + 1}", "255.255.255.252", 5000, False) for i in range(4)]
    # Nothing is wrong with this shelf, so its network cards are not restarted.
    assert [iom.fabric_card_resets for iom in fake.shelf.ioms] == [[], []]
    jbofs.middleware["jbof.find_missing_drives"].assert_called_once()
    jbofs.middleware["jbof.nvme_connect"].assert_called_once_with("169.254.20.1")
    assert fake.shelf.unhandled == []


@pytest.mark.asyncio
async def test_create_without_the_second_iom(jbofs, fake):
    """The address of an IOM that does not answer is not stored."""
    fake.shelf.ioms[0].mgmt.address, fake.shelf.ioms[1].mgmt.address = fake.mgmt_ips[0], DEAD_IP
    entry = await jbofs.create(fake)
    assert entry.get("mgmt_ip2") is None
    assert jbofs.service.logger.info.call_args.args[1] == DEAD_IP


@pytest.mark.asyncio
async def test_create_with_a_wrong_address(jbofs, fake):
    """It is a validation error, and it says why. It used to be an internal error."""
    errors = await create_errors(jbofs, fake, mgmt_ip1=DEAD_IP)
    assert list(errors) == ["mgmt_ip1"]
    assert errors["mgmt_ip1"].startswith(f"Not a redfish management interface: {DEAD_IP}")
    errors = await create_errors(jbofs, fake, mgmt_ip2=DEAD_IP)
    assert list(errors) == ["mgmt_ip2"]
    errors = await create_errors(jbofs, fake, mgmt_ip1=DEAD_IP, mgmt_ip2=fake.mgmt_ips[1])
    assert list(errors) == ["mgmt_ip1"]


@pytest.mark.asyncio
async def test_create_with_a_wrong_password(jbofs, fake, other_fake):
    assert await create_errors(jbofs, fake, mgmt_password="wrong", mgmt_ip2=fake.mgmt_ips[1]) == {
        "mgmt_username": "Invalid username or password"
    }
    other_fake.shelf.set_password(NEW_PASSWORD)
    assert await create_errors(jbofs, fake, mgmt_ip2=other_fake.mgmt_ips[1]) == {
        "mgmt_ip2": "Invalid username or password"
    }


@pytest.mark.asyncio
async def test_create_with_the_addresses_of_two_shelves(jbofs, fake, other_fake):
    assert await create_errors(jbofs, fake, mgmt_ip2=other_fake.mgmt_ips[1]) == {
        "mgmt_ip2": "UUID does not match other IP address."
    }


@pytest.mark.asyncio
async def test_create_twice(jbofs, fake):
    jbofs.rows[1] = row_for(fake)
    with pytest.raises(ValidationErrors, match="already in database"):
        await jbofs.create(fake)


@pytest.mark.asyncio
async def test_create_without_a_cable(jbofs, fake):
    """The shelf is put back when no link reaches it."""
    jbofs.cables["", "mlx5_0"] = None
    assert await create_errors(jbofs, fake) == {"mgmt_ip1": "Unable to communicate with the expansion shelf"}
    assert jbofs.links == []


@pytest.mark.asyncio
async def test_create_that_fails_in_the_middle(jbofs, fake):
    """The host and the shelf are put back."""
    jbofs.middleware["jbof.nvme_connect"].side_effect = CallError("cannot connect")
    errors = await create_errors(jbofs, fake)
    assert "Failed to add JBOF: " in errors["mgmt_ip1"] and "cannot connect" in errors["mgmt_ip1"]
    assert jbofs.links == []


@pytest.mark.asyncio
async def test_create_after_a_refused_port_setting(jbofs, fake, monkeypatch):
    """The other ports are still set. The port has no address then, so the JBOF is not added."""
    refuse_port(fake, monkeypatch, "IOM1", "1")
    errors = await create_errors(jbofs, fake)
    assert errors["mgmt_ip1"].startswith("JBOF does not have expected IPs")
    [first, *_] = jbofs.wiring.logger.warning.call_args_list
    assert first.args[1] == "IOM1/Ethernet1"


def refuse_port(fake, monkeypatch, iom, number):
    """Make the shelf refuse each change of one port with HTTP 400."""
    [route] = [methods for _, methods in fake.service.routes if fake.service.set_fabric_interface in methods.values()]
    change = fake.service.set_fabric_interface
    monkeypatch.setitem(route, "POST", RefusePort(change, iom, number))


class RefusePort:
    def __init__(self, change, iom, number):
        self.change, self.refused = change, (iom, number)

    def __call__(self, iom, target, port, data):
        # An empty list of addresses is something that the fake refuses.
        return self.change(iom, target, port, {"IPv4StaticAddresses": []} if (target, port) == self.refused else data)


@pytest.mark.asyncio
async def test_new_password_works_at_once(fake):
    jbofs = Jbofs(row_for(fake))
    assert read_ports(jbofs.row)
    fake.shelf.set_password(NEW_PASSWORD)
    await jbofs.update(1, mgmt_password=NEW_PASSWORD)
    assert jbofs.row == row_for(fake, mgmt_password=NEW_PASSWORD)
    assert read_ports(jbofs.row)


@pytest.mark.asyncio
async def test_update_checks_the_password(fake):
    jbofs = Jbofs(row_for(fake))
    with pytest.raises(ValidationErrors, match="Invalid username or password"):
        await jbofs.update(1, mgmt_password="wrong")
    assert jbofs.row["mgmt_password"] == SITE_PASSWORD


@pytest.mark.asyncio
async def test_delete(jbofs, fake):
    await jbofs.create(fake)
    assert await jbofs.remove(1)
    assert (jbofs.rows, jbofs.links) == ({}, [])
    ports = [(port.address, port.mtu, port.dhcp) for iom in fake.shelf.ioms for port in iom.ports]
    assert ports == [("0.0.0.0", 1500, True)] * 4
    jbofs.service.call2.assert_not_awaited()


@pytest.mark.asyncio
async def test_delete_after_a_refused_port_setting(jbofs, fake, monkeypatch):
    await jbofs.create(fake)
    refuse_port(fake, monkeypatch, "IOM1", "1")
    assert await jbofs.remove(1)
    assert [port.dhcp for iom in fake.shelf.ioms for port in iom.ports] == [False, True, True, True]
    jbofs.service.call2.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("changes", ({"mgmt_ip1": DEAD_IP, "mgmt_ip2": DEAD_IP}, {"mgmt_password": "wrong"}))
async def test_delete_without_the_shelf(fake, changes):
    """This needs ``force``. The host's end is then still removed, and an alert says that the shelf was not changed."""
    jbofs = Jbofs(row_for(fake, **changes))
    jbofs.links = [{"id": 1, "node": "", "ifname": "mlx5_0", "address": "169.254.20.2"}]
    with pytest.raises(CallError, match="Unable to read the shelf: "):
        await jbofs.remove(1)
    assert len(jbofs.rows) == len(jbofs.links) == 1

    assert await jbofs.remove(1, force=True)
    assert (jbofs.rows, jbofs.links) == ({}, [])
    jbofs.service.call2.assert_awaited_once()
