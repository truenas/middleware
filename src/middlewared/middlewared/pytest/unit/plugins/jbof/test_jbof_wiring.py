"""How the drives of a JBOF are connected, with truenas_pyenclosure against the fake ES24N."""

import asyncio
from unittest.mock import AsyncMock, Mock, call

import pytest
from truenas_pyenclosure.jbof.es24n.shelf import Es24nShelf

from middlewared.plugins.jbof import wiring
from middlewared.pytest.unit.plugins.jbof.fake_jbof import Jbofs, row_for
from middlewared.service import CallError, ValidationErrors

SHELF_IPS = [f"169.254.20.{4 * i + 1}" for i in range(4)]


@pytest.fixture
def jbofs(fake):
    return Jbofs(row_for(fake))


@pytest.fixture
def ha(jbofs):
    """The same JBOFs on an HA system. ``failover.call_remote`` calls the method, and records the call."""
    jbofs.remote = Mock(side_effect=Remote(jbofs.middleware))
    jbofs.middleware |= {
        "failover.licensed": AsyncMock(return_value=True),
        "failover.remote_connected": Mock(return_value=True),
        "failover.node": Mock(return_value="A"),
        "failover.call_remote": jbofs.remote,
    }
    return jbofs


class Remote:
    def __init__(self, middleware):
        self.middleware = middleware

    def __call__(self, method, args=()):
        return self.middleware[method](*args)


def reset_types(fake):
    return [iom.fabric_card_resets for iom in fake.shelf.ioms]


def drive_requests(fake):
    """The bay of each power change that the shelf did."""
    paths = [target for _, method, target, _ in fake.shelf.requests if method == "POST"]
    return [int(path.split("/")[6]) for path in paths if path.endswith("/Drive.Reset")]


def test_hardwire_shelf_waits_for_the_links(jbofs, fake, sleep):
    """It waits for the ports that had a link before, and not for the one without a cable."""
    fake.shelf.set_cabled(False, iom="IOM2", port=2)
    sleep.side_effect = Cable(fake.shelf, seconds=3)
    fake.shelf.listeners.append(Unplug(fake.shelf))
    jbofs.wiring.hardwire_shelf(jbofs.row)
    # The last wait comes after the read that finds the link.
    assert sleep.call_count == 4
    assert [port.address for iom in fake.shelf.ioms for port in iom.ports] == SHELF_IPS


class Unplug:
    """Take the link of the first port away with the first change."""

    def __init__(self, shelf):
        self.shelf = shelf

    def __call__(self, shelf):
        shelf.set_cabled(False, iom="IOM1", port=1)


class Cable:
    """Give the link of the first port back after a number of waits."""

    def __init__(self, shelf, seconds):
        self.shelf, self.seconds = shelf, seconds

    def __call__(self, seconds):
        self.seconds -= seconds
        if not self.seconds:
            self.shelf.set_cabled(True, iom="IOM1", port=1)


def test_hardwire_shelf_through_the_second_iom(jbofs, fake, sleep):
    """The first IOM is dead. Nothing listens at its address."""
    jbofs.wiring.hardwire_shelf(jbofs.row | {"mgmt_ip1": "127.0.0.1:1"})
    assert [port.address for iom in fake.shelf.ioms for port in iom.ports] == SHELF_IPS


def test_hardwire_shelf_goes_on_without_the_link(jbofs, fake, sleep):
    fake.shelf.listeners.append(Unplug(fake.shelf))
    jbofs.wiring.hardwire_shelf(jbofs.row)
    assert sleep.call_count == wiring.JBOFService.JBOF_CONFIG_DELAY_SECS


@pytest.mark.asyncio
async def test_hardwire_host_restarts_the_data_path_once(jbofs, fake, sleep):
    """When no port of the shelf can be reached, both network cards are restarted and all is tried again."""
    jbofs.wiring.hardwire_shelf(jbofs.row)
    sleep.reset_mock()
    jbofs.cables["", "mlx5_0"] = None
    sleep.side_effect = Connect(jbofs.cables, {("", "mlx5_0"): SHELF_IPS[2]})
    verrors = ValidationErrors()
    await jbofs.wiring.hardwire_host(jbofs.row, "schema", verrors)
    assert not verrors
    assert [link["address"] for link in jbofs.links] == ["169.254.20.10"]
    assert reset_types(fake) == [["GracefulRestart"]] * 2
    assert sleep.call_args_list == [call(30)]


class Connect:
    def __init__(self, cables, new):
        self.cables, self.new = cables, new

    def __call__(self, seconds):
        self.cables.update(self.new)


@pytest.mark.asyncio
@pytest.mark.parametrize("workarounds, restarts", ((None, 1), ({}, 0)))
async def test_hardwire_host_that_reaches_nothing(jbofs, fake, sleep, monkeypatch, workarounds, restarts):
    """The cards are only restarted when the shelf needs this workaround."""
    if workarounds is not None:
        monkeypatch.setattr(wiring, "open_shelf", OpenWithout(wiring.open_shelf, workarounds))
    jbofs.wiring.hardwire_shelf(jbofs.row)
    jbofs.cables["", "mlx5_0"] = None
    verrors = ValidationErrors()
    await jbofs.wiring.hardwire_host(jbofs.row, "schema", verrors)
    [error] = verrors.errors
    assert error.errmsg == "Unable to communicate with the expansion shelf"
    assert reset_types(fake) == [["GracefulRestart"] * restarts] * 2
    # Each pass tries the link with each port.
    assert jbofs.middleware["rdma.interface.create"].call_count == 4 * (restarts + 1)


class OpenWithout:
    """Open a shelf that needs other workarounds than an ES24N."""

    def __init__(self, open_shelf, workarounds):
        self.open_shelf, self.workarounds = open_shelf, workarounds

    def __call__(self, jbof):
        shelf = self.open_shelf(jbof)
        return Es24nShelf(clients=shelf.clients, root=shelf.root, workarounds=self.workarounds)


def test_restart_that_fails(jbofs, fake, sleep):
    """The caller tries again, because a part of the shelf can have restarted."""
    assert jbofs.wiring.restart_data_path(jbofs.row | {"mgmt_password": "wrong"})
    assert "password is wrong" in str(jbofs.wiring.logger.warning.call_args)
    assert sleep.call_args_list == [call(30)]


@pytest.mark.asyncio
async def test_hardwire_host_on_ha(ha, fake, sleep):
    """Each controller gets its own link. The password of the shelf is not sent to the other one."""
    ha.wiring.hardwire_shelf(ha.row)
    ha.cables |= {("A", "mlx5_0"): SHELF_IPS[0], ("B", "mlx5_0"): SHELF_IPS[2]}
    ha.middleware["rdma.get_link_choices"] = Mock(return_value=[{"rdma": "mlx5_0"}])
    verrors = ValidationErrors()
    await ha.wiring.hardwire_host(ha.row, "schema", verrors)
    assert not verrors
    assert {(link["node"], link["address"]) for link in ha.links} == {("A", "169.254.20.2"), ("B", "169.254.20.10")}
    assert reset_types(fake) == [[], []]


@pytest.mark.asyncio
async def test_hardwire_host_restarts_when_one_controller_reaches_nothing(ha, fake, sleep):
    ha.wiring.hardwire_shelf(ha.row)
    sleep.reset_mock()
    ha.cables["A", "mlx5_0"] = SHELF_IPS[0]
    sleep.side_effect = Connect(ha.cables, {("B", "mlx5_0"): SHELF_IPS[2]})
    ha.middleware["rdma.get_link_choices"] = Mock(return_value=[{"rdma": "mlx5_0"}])
    verrors = ValidationErrors()
    await ha.wiring.hardwire_host(ha.row, "schema", verrors)
    assert not verrors
    assert {link["node"] for link in ha.links} == {"A", "B"}
    assert reset_types(fake) == [["GracefulRestart"]] * 2
    assert sleep.call_args_list == [call(30)]


@pytest.mark.asyncio
async def test_missing_drives_are_power_cycled(jbofs, fake, sleep):
    jbofs.links = [{"id": 1, "node": "", "ifname": "mlx5_0", "address": "169.254.20.2"}]
    # A link to a different shelf
    jbofs.links.append({"id": 2, "node": "", "ifname": "mlx5_1", "address": "169.254.21.2"})
    find = jbofs.middleware["jbof.find_missing_drives"] = Mock(return_value=[fake.shelf.nqn(2)])
    await jbofs.wiring.recover_missing_drives(jbofs.row)
    find.assert_called_once_with([SHELF_IPS[0]], [fake.shelf.nqn(1), fake.shelf.nqn(2)])
    assert drive_requests(fake) == [2, 2]
    assert fake.shelf.slot(2).drive.powered
    assert sleep.call_args_list == [call(30)]


@pytest.mark.asyncio
async def test_all_drives_are_there(jbofs, fake, sleep):
    await jbofs.wiring.recover_missing_drives(jbofs.row)
    assert drive_requests(fake) == []
    sleep.assert_not_called()


@pytest.mark.asyncio
async def test_drives_are_not_checked(jbofs, fake, monkeypatch):
    """A shelf that does not need this workaround, one without drives and one that cannot be read."""
    find = jbofs.middleware["jbof.find_missing_drives"] = Mock(return_value=[fake.shelf.nqn(2)])
    with monkeypatch.context() as patch:
        patch.setattr(wiring, "open_shelf", OpenWithout(wiring.open_shelf, {}))
        await jbofs.wiring.recover_missing_drives(jbofs.row)
    await jbofs.wiring.recover_missing_drives(jbofs.row | {"mgmt_password": "wrong"})
    for bay in (1, 2):
        fake.shelf.remove_drive(bay)
    await jbofs.wiring.recover_missing_drives(jbofs.row)
    find.assert_not_called()
    assert jbofs.wiring.logger.warning.call_count == 1


@pytest.mark.asyncio
async def test_drives_missing_on_the_other_controller(ha, fake, sleep):
    """The other controller only gets the names of the drives, because it does not have the password of a new JBOF."""
    ha.links = [{"id": 1, "node": "A", "ifname": "mlx5_0", "address": "169.254.20.2"}]
    ha.middleware["jbof.find_missing_drives"] = Mock(side_effect=[[], [fake.shelf.nqn(1)]])
    await ha.wiring.recover_missing_drives(ha.row)
    assert ha.remote.call_args_list == [
        call("rdma.interface.query"),
        call("jbof.find_missing_drives", [[SHELF_IPS[0]], [fake.shelf.nqn(1), fake.shelf.nqn(2)]]),
    ]
    assert drive_requests(fake) == [1, 1]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error, warnings", ((CallError("no such method", CallError.ENOMETHOD), 0), (CallError("failed"), 1), (OSError(), 1))
)
async def test_other_controller_that_cannot_check(ha, fake, sleep, error, warnings):
    """It can have a version without this method during an upgrade. The drives missing here are still recovered."""
    ha.links = [{"id": 1, "node": "A", "ifname": "mlx5_0", "address": "169.254.20.2"}]
    ha.middleware["jbof.find_missing_drives"] = Mock(side_effect=[[fake.shelf.nqn(2)], error])
    await ha.wiring.recover_missing_drives(ha.row)
    assert drive_requests(fake) == [2, 2]
    assert ha.wiring.logger.warning.call_count == warnings


def test_power_cycle_goes_on_after_an_error(jbofs, fake, sleep):
    """Bay 5 is empty, and the fake refuses the request for it."""
    shelf = wiring.open_shelf(jbofs.row)
    jbofs.wiring.power_cycle_drives(shelf, [1, 5, 2])
    assert drive_requests(fake) == [1, 5, 2] * 2
    assert jbofs.wiring.logger.warning.call_args.args[1:] == (1, 3, [5])


@pytest.mark.asyncio
async def test_find_missing_drives(jbofs, monkeypatch):
    """A drive is missing when one address does not show it. An address that cannot be asked says nothing."""
    outputs = {
        "ip1": b"=====Discovery Log Entry 0======\ntrtype:  rdma\nsubnqn:  drive1\ntraddr:  ip1\nsubnqn:  drive2\n",
        "ip2": b"subnqn:  drive2\nsubnqn:  drive3\n",
    }
    monkeypatch.setattr(asyncio, "create_subprocess_exec", Nvme(outputs))
    drives = ["drive1", "drive2", "drive3"]
    assert await jbofs.wiring.find_missing_drives(["ip1"], drives) == ["drive3"]
    assert await jbofs.wiring.find_missing_drives(["ip1", "ip2"], drives) == ["drive1", "drive3"]
    assert await jbofs.wiring.find_missing_drives(["dead", "ip2"], drives) == ["drive1"]
    assert await jbofs.wiring.find_missing_drives([], drives) == []


class Nvme:
    """Stand in for ``nvme discover``, with its output for each address."""

    def __init__(self, outputs):
        self.outputs = outputs

    async def __call__(self, *command, **kwargs):
        assert command[:5] == ("nvme", "discover", "-t", "rdma", "-a")
        if command[5] not in self.outputs:
            raise OSError
        return Mock(communicate=AsyncMock(return_value=(self.outputs[command[5]], b"")))
