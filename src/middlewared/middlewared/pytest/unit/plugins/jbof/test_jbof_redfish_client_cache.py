"""NAS-145397: cached Redfish clients must be dropped when the JBOF configuration changes.

After the shelf's password was changed and ``jbof.update`` stored the new one, the cached clients kept
logging in with the old password, so the enclosure view, slot identify and the JBOF alert failed until
middlewared restarted. ``jbof.update`` now drops the cached clients for a JBOF whose mgmt IPs,
credentials or UUID changed, on both controllers.

Runs ``jbof.update`` and middleware's real clients against the fake ES24N.
"""

import contextlib
from unittest.mock import AsyncMock, Mock

import pytest

from middlewared.plugins.enclosure_ import jbof_enclosures
from middlewared.plugins.enclosure_.jbof import es24n
from middlewared.plugins.jbof.crud import JBOFService
from middlewared.plugins.jbof.redfish import AsyncRedfishClient, RedfishClient
from middlewared.plugins.jbof.redfish import client as redfish_client
from middlewared.pytest.unit.middleware import Middleware
from middlewared.service import CallError
from middlewared.test.integration.fake_servers.es24n.model import Shelf
from middlewared.test.integration.fake_servers.es24n.server import FakeES24N
from middlewared.utils.filter_list import filter_list

NEW_PASSWORD = "changed-on-the-shelf"


@pytest.fixture
def fake(monkeypatch):
    RedfishClient.setup()
    # Start from empty caches and leave them that way.
    monkeypatch.setattr(RedfishClient, "client_cache", {})
    monkeypatch.setattr(AsyncRedfishClient, "client_cache", {})
    monkeypatch.setattr(es24n, "get_sys_class_nvme", lambda: {})
    with FakeES24N(Shelf(drives=2)) as fake:
        yield fake


class Jbof:
    """A ``JBOFService`` with one JBOF row for the fake shelf, and a mocked middleware.

    Redfish clients that look up the JBOF themselves (``cache_get`` without the config) get this
    row through the stand-in for middleware's internal socket.
    """

    def __init__(self, fake, monkeypatch, **changes):
        ip1, ip2 = fake.mgmt_ips
        self.row = {
            "id": 1,
            "index": 0,
            "description": "",
            "uuid": fake.shelf.uuid,
            "mgmt_ip1": ip1,
            "mgmt_ip2": ip2,
            "mgmt_username": "Admin",
            "mgmt_password": fake.shelf.password,
        }
        self.row.update(changes)
        self.middleware = Middleware()
        self.middleware["jbof.licensed"] = Mock(return_value=1)
        self.middleware["datastore.update"] = Mock(side_effect=self._datastore_update)
        self.middleware["jbof.query"] = Mock(side_effect=lambda *args: [dict(self.row)])
        self.service = JBOFService(self.middleware)
        self.service.get_instance = AsyncMock(side_effect=lambda id_: dict(self.row))
        monkeypatch.setattr(redfish_client, "Client", lambda *args, **kwargs: self._internal_client())

    def _datastore_update(self, datastore, id_, new, options):
        self.row = dict(new)

    @contextlib.contextmanager
    def _internal_client(self):
        client = Mock()
        client.call = lambda method, filters=None: filter_list([dict(self.row)], filters or [])
        yield client

    async def update(self, **data):
        # Unwrapped to skip the API argument check, which rejects the fake's host:port mgmt IPs.
        return await JBOFService.do_update.__wrapped__(self.service, self.row["id"], data)

    def sync_client(self, mgmt_ip):
        return RedfishClient.cache_get(mgmt_ip, [dict(self.row)])

    async def async_client(self):
        return await AsyncRedfishClient.cache_get(self.row["uuid"], [dict(self.row)])


async def close_async_clients():
    for client in list(AsyncRedfishClient.client_cache.values()):
        await client.close()


def logins(fake):
    """How many times a client has checked its credentials (HTTP Basic login is a GET of Sessions)."""
    return sum(1 for _, method, target, _ in fake.shelf.requests if target.startswith("/redfish/v1/SessionService"))


@pytest.mark.asyncio
async def test_password_change_drops_cached_clients(fake, monkeypatch):
    jbof = Jbof(fake, monkeypatch)
    ip1, ip2 = fake.mgmt_ips
    stale_sync = [jbof.sync_client(ip1), jbof.sync_client(ip2)]
    stale_async = await jbof.async_client()
    assert await stale_async.chassis()

    fake.shelf.set_password(NEW_PASSWORD)
    await jbof.update(mgmt_password=NEW_PASSWORD)
    try:
        # validate() logged in to mgmt_ip1 with the new password and cached that client: it is kept.
        kept = RedfishClient.client_cache[ip1]
        assert kept is not stale_sync[0]
        assert kept.password == NEW_PASSWORD
        # The rest are dropped, and the async client is closed.
        assert ip2 not in RedfishClient.client_cache
        assert fake.shelf.uuid not in AsyncRedfishClient.client_cache
        assert not stale_async._sessions

        # They are recreated from the new configuration and work.
        assert jbof.sync_client(ip2) is not stale_sync[1]
        assert jbof.sync_client(ip2).get_uri("/redfish/v1/Chassis/2U24/Drives?$expand=.", False)["Members"]
        assert await (await jbof.async_client()).get("/Chassis/2U24")
    finally:
        await close_async_clients()


@pytest.mark.asyncio
async def test_enclosure_view_recovers_after_password_change(fake, monkeypatch):
    jbof = Jbof(fake, monkeypatch)
    [enclosure] = await jbof_enclosures.map_jbof([dict(jbof.row)])
    assert enclosure["id"] == fake.shelf.uuid

    fake.shelf.set_password(NEW_PASSWORD)
    await jbof.update(mgmt_password=NEW_PASSWORD)
    try:
        # enclosure2.query passes a fresh jbof.query to map_jbof.
        enclosures = await jbof_enclosures.map_jbof([dict(jbof.row)])
        assert [e["id"] for e in enclosures] == [fake.shelf.uuid]
    finally:
        await close_async_clients()


@pytest.mark.asyncio
async def test_slot_identify_recovers_after_password_change(fake, monkeypatch):
    jbof = Jbof(fake, monkeypatch)
    uuid = fake.shelf.uuid
    await jbof_enclosures.set_slot_status(uuid, 3, "IDENTIFY")
    assert fake.shelf.slot(3).identify

    fake.shelf.set_password(NEW_PASSWORD)
    await jbof.update(mgmt_password=NEW_PASSWORD)
    try:
        await jbof_enclosures.set_slot_status(uuid, 3, "CLEAR")
        assert not fake.shelf.slot(3).identify
    finally:
        await close_async_clients()


@pytest.mark.asyncio
async def test_mgmt_ip2_change_drops_async_client(fake, monkeypatch):
    # As after jbof.create when the second IP could not be detected; it is set later.
    jbof = Jbof(fake, monkeypatch, mgmt_ip2=None)
    single = await jbof.async_client()

    await jbof.update(mgmt_ip2=fake.mgmt_ips[1])
    try:
        assert fake.shelf.uuid not in AsyncRedfishClient.client_cache
        assert not single._sessions
        redfish = await jbof.async_client()
        assert redfish.base_urls == fake.urls
    finally:
        await close_async_clients()


@pytest.mark.asyncio
async def test_unchanged_update_keeps_cached_clients(fake, monkeypatch):
    jbof = Jbof(fake, monkeypatch)
    ip2 = fake.mgmt_ips[1]
    sync2 = jbof.sync_client(ip2)
    redfish = await jbof.async_client()
    try:
        assert await redfish.get("/Chassis/2U24")  # logs in
        await jbof.update(description="no Redfish settings changed")
        assert RedfishClient.client_cache[ip2] is sync2
        assert AsyncRedfishClient.client_cache[fake.shelf.uuid] is redfish
        before = logins(fake)
        assert await redfish.get("/Chassis/2U24")
        assert logins(fake) == before
    finally:
        await close_async_clients()


@pytest.mark.asyncio
async def test_uuid_change_drops_both_uuids(fake, monkeypatch):
    jbof = Jbof(fake, monkeypatch)
    old = dict(jbof.row)
    old_client = await jbof.async_client()
    fake.shelf.reset()
    new = dict(old, uuid=fake.shelf.uuid, mgmt_password=fake.shelf.password)
    jbof.row = new
    new_client = await jbof.async_client()

    await jbof.service.invalidate_redfish_clients(old, new)

    assert AsyncRedfishClient.client_cache == {}
    assert RedfishClient.client_cache == {}
    assert not old_client._sessions
    assert not new_client._sessions


@pytest.mark.asyncio
async def test_other_controller_is_told_to_drop_its_clients(fake, monkeypatch):
    jbof = Jbof(fake, monkeypatch)
    jbof.middleware["failover.licensed"] = AsyncMock(return_value=True)
    jbof.middleware["failover.call_remote"] = call_remote = AsyncMock()

    fake.shelf.set_password(NEW_PASSWORD)
    await jbof.update(mgmt_password=NEW_PASSWORD)

    [call] = call_remote.call_args_list
    method, (uuids, mgmt_ips), options = call.args
    assert method == "jbof.drop_redfish_clients"
    assert uuids == [fake.shelf.uuid]
    # The other controller has no client from validate(), so it drops both IPs.
    assert sorted(mgmt_ips) == sorted(fake.mgmt_ips)
    assert options == {"raise_connect_error": False}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error",
    (
        # The other controller runs a version without jbof.drop_redfish_clients (during an upgrade).
        CallError("no such method", CallError.ENOMETHOD),
        CallError("failed"),
        RuntimeError("failed"),
    ),
)
async def test_other_controller_failure_does_not_fail_update(fake, monkeypatch, error):
    jbof = Jbof(fake, monkeypatch)
    jbof.middleware["failover.licensed"] = AsyncMock(return_value=True)
    jbof.middleware["failover.call_remote"] = AsyncMock(side_effect=error)

    fake.shelf.set_password(NEW_PASSWORD)
    await jbof.update(mgmt_password=NEW_PASSWORD)

    assert jbof.row["mgmt_password"] == NEW_PASSWORD


@pytest.mark.asyncio
async def test_drop_redfish_clients(fake, monkeypatch):
    # What the other controller runs.
    jbof = Jbof(fake, monkeypatch)
    ip1, ip2 = fake.mgmt_ips
    jbof.sync_client(ip1)
    jbof.sync_client(ip2)
    redfish = await jbof.async_client()

    await jbof.service.drop_redfish_clients([fake.shelf.uuid, "not-cached"], [ip1, ip2, "192.0.2.99"])

    assert RedfishClient.client_cache == {}
    assert AsyncRedfishClient.client_cache == {}
    assert not redfish._sessions
