"""NAS-145397: cached Redfish clients must be dropped when the JBOF configuration changes.

After the shelf's password was changed and ``jbof.update`` stored the new one, the cached clients kept
logging in with the old password until middlewared restarted. ``jbof.update`` now drops the cached
clients for a JBOF whose mgmt IPs, credentials or UUID changed, on both controllers.

Runs ``jbof.update`` and middleware's real client against the fake ES24N.
"""

from unittest.mock import AsyncMock, Mock

import pytest

from middlewared.plugins.jbof.crud import JBOFService
from middlewared.plugins.jbof.redfish import RedfishClient
from middlewared.pytest.unit.middleware import Middleware
from middlewared.service import CallError
from middlewared.test.integration.fake_servers.es24n.model import Shelf
from middlewared.test.integration.fake_servers.es24n.server import FakeES24N

NEW_PASSWORD = "changed-on-the-shelf"


@pytest.fixture
def fake(monkeypatch):
    # Start from an empty cache and leave it that way.
    monkeypatch.setattr(RedfishClient, "client_cache", {})
    with FakeES24N(Shelf(drives=2)) as fake:
        yield fake


class Jbof:
    """A ``JBOFService`` with one JBOF row for the fake shelf, and a mocked middleware."""

    def __init__(self, fake, **changes):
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

    def _datastore_update(self, datastore, id_, new, options):
        self.row = dict(new)

    async def update(self, **data):
        # Unwrapped to skip the API argument check, which rejects the fake's host:port mgmt IPs.
        return await JBOFService.do_update.__wrapped__(self.service, self.row["id"], data)

    def sync_client(self, mgmt_ip):
        return RedfishClient.cache_get(mgmt_ip, [dict(self.row)])


@pytest.mark.asyncio
async def test_password_change_drops_cached_clients(fake):
    jbof = Jbof(fake)
    ip1, ip2 = fake.mgmt_ips
    stale = [jbof.sync_client(ip1), jbof.sync_client(ip2)]

    fake.shelf.set_password(NEW_PASSWORD)
    await jbof.update(mgmt_password=NEW_PASSWORD)
    # validate() logged in to mgmt_ip1 with the new password and cached that client: it is kept.
    kept = RedfishClient.client_cache[ip1]
    assert kept is not stale[0]
    assert kept.password == NEW_PASSWORD
    # The other one is dropped, and it is recreated from the new configuration and works.
    assert ip2 not in RedfishClient.client_cache
    assert jbof.sync_client(ip2) is not stale[1]
    assert jbof.sync_client(ip2).get_uri("/redfish/v1/Chassis/2U24/Drives?$expand=.", False)["Members"]


@pytest.mark.asyncio
async def test_unchanged_update_keeps_cached_clients(fake):
    jbof = Jbof(fake)
    ip2 = fake.mgmt_ips[1]
    sync2 = jbof.sync_client(ip2)
    await jbof.update(description="no Redfish settings changed")
    assert RedfishClient.client_cache[ip2] is sync2


@pytest.mark.asyncio
async def test_uuid_change_drops_cached_clients(fake):
    jbof = Jbof(fake)
    old = dict(jbof.row)
    for ip in fake.mgmt_ips:
        jbof.sync_client(ip)

    await jbof.service.invalidate_redfish_clients(old, old | {"uuid": "changed"})

    assert RedfishClient.client_cache == {}


@pytest.mark.asyncio
async def test_other_controller_is_told_to_drop_its_clients(fake):
    jbof = Jbof(fake)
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
async def test_other_controller_failure_does_not_fail_update(fake, error):
    jbof = Jbof(fake)
    jbof.middleware["failover.licensed"] = AsyncMock(return_value=True)
    jbof.middleware["failover.call_remote"] = AsyncMock(side_effect=error)

    fake.shelf.set_password(NEW_PASSWORD)
    await jbof.update(mgmt_password=NEW_PASSWORD)

    assert jbof.row["mgmt_password"] == NEW_PASSWORD


@pytest.mark.asyncio
async def test_drop_redfish_clients(fake):
    # What the other controller runs.
    jbof = Jbof(fake)
    ip1, ip2 = fake.mgmt_ips
    jbof.sync_client(ip1)
    jbof.sync_client(ip2)

    await jbof.service.drop_redfish_clients([fake.shelf.uuid, "not-cached"], [ip1, ip2, "192.0.2.99"])

    assert RedfishClient.client_cache == {}
