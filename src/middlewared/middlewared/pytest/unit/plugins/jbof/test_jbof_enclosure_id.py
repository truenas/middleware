"""A shelf that reports a different UUID than its JBOF, until ``jbof.reapply_config`` is run.

After a config reset the shelf reports a new UUID, and TrueNAS keeps the old one until
``jbof.reapply_config`` stores the new one. In the meantime the enclosure must keep the stored UUID
as its id: the UI passes that id back to set drive identify LEDs, and the Redfish clients are cached
by the stored UUID. The enclosure's dmi is the UUID the shelf reports, and the JBOF alert reports
the mismatch. Runs middleware's real clients against the fake ES24N.
"""

import pytest

from middlewared.alert.source.jbof import JBOFAlertSource, JBOFUUIDMismatchAlertClass
from middlewared.plugins.enclosure_ import jbof_enclosures
from middlewared.plugins.enclosure_.jbof import es24n
from middlewared.plugins.jbof.redfish import AsyncRedfishClient, RedfishClient
from middlewared.pytest.unit.plugins.jbof.test_jbof_redfish_client_cache import Jbof, close_async_clients
from middlewared.test.integration.fake_servers.es24n.model import Shelf
from middlewared.test.integration.fake_servers.es24n.server import FakeES24N

# Not the fake's default, so that a config reset changes it.
SITE_PASSWORD = "set-at-install"


@pytest.fixture
def fake(monkeypatch):
    # Start from empty caches and leave them that way.
    monkeypatch.setattr(RedfishClient, "client_cache", {})
    monkeypatch.setattr(AsyncRedfishClient, "client_cache", {})
    monkeypatch.setattr(es24n, "get_sys_class_nvme", lambda: {})
    with FakeES24N(Shelf(drives=2)) as fake:
        fake.shelf.set_password(SITE_PASSWORD)
        yield fake


async def reset_and_restart(jbof, fake):
    """A config reset, and the shelf set up again with the stored password, but jbof.reapply_config
    not run yet. Then the cached clients are rebuilt, as when middlewared restarts, so they read
    the shelf's new UUID."""
    fake.shelf.reset()
    fake.shelf.set_password(jbof.row["mgmt_password"])
    await close_async_clients()
    AsyncRedfishClient.client_cache.clear()


@pytest.mark.asyncio
async def test_enclosure_keeps_stored_uuid_after_reset(fake, monkeypatch):
    """The enclosure keeps its id, and identify LEDs keep working, until the new UUID is stored."""
    jbof = Jbof(fake, monkeypatch)
    stored_uuid = fake.shelf.uuid

    await reset_and_restart(jbof, fake)
    assert fake.shelf.uuid != stored_uuid
    try:
        assert (await jbof.async_client()).uuid == fake.shelf.uuid

        # The enclosure view, as enclosure2.query builds it, still lists the shelf under the stored UUID.
        [enclosure] = await jbof_enclosures.map_jbof([dict(jbof.row)])
        assert enclosure["id"] == stored_uuid
        assert enclosure["dmi"] == fake.shelf.uuid

        # The UI sets an identify LED with the enclosure id it was given, which finds the shelf.
        await jbof_enclosures.set_slot_status(enclosure["id"], 3, "IDENTIFY")
        assert fake.shelf.slot(3).identify
    finally:
        await close_async_clients()


@pytest.mark.asyncio
async def test_alert_reports_uuid_mismatch(fake, monkeypatch):
    """The JBOF alert reports the mismatch, and not a communication failure as it used to."""
    jbof = Jbof(fake, monkeypatch, description="shelf 1")
    stored_uuid = fake.shelf.uuid
    jbof.middleware["enclosure2.map_jbof"] = lambda: jbof_enclosures.map_jbof([dict(jbof.row)])
    alert_source = JBOFAlertSource(jbof.middleware)
    try:
        assert await alert_source.check() == []

        # Reset and set up again, with the same cached clients: no restart is needed for the alert,
        # because the shelf's service root is fetched again on each check.
        fake.shelf.reset()
        fake.shelf.set_password(jbof.row["mgmt_password"])
        [alert] = await alert_source.check()
        assert alert.klass is JBOFUUIDMismatchAlertClass
        assert alert.args == {
            "desc": "shelf 1",
            "ip1": jbof.row["mgmt_ip1"],
            "ip2": jbof.row["mgmt_ip2"],
            "reported": fake.shelf.uuid,
            "configured": stored_uuid,
        }

        # What jbof.reapply_config does: store the new UUID and drop the cached clients.
        jbof.row["uuid"] = fake.shelf.uuid
        await close_async_clients()
        AsyncRedfishClient.client_cache.clear()
        assert await alert_source.check() == []
    finally:
        await close_async_clients()
