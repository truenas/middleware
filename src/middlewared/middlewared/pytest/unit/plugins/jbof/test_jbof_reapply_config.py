"""``jbof.reapply_config`` stores the UUID a reset or replaced shelf now reports.

The shelf at a JBOF's mgmt IPs, reached with the stored credentials, is that JBOF. Runs
``jbof.reapply_config`` and middleware's real clients against the fake ES24N; rewiring the shelf and
attaching drives are mocked.
"""

from unittest.mock import AsyncMock, Mock

import pytest

from middlewared.plugins.enclosure_ import jbof_enclosures
from middlewared.plugins.enclosure_.jbof import es24n
from middlewared.plugins.jbof.crud import JBOFService
from middlewared.plugins.jbof.redfish import AsyncRedfishClient, RedfishClient
from middlewared.pytest.unit.plugins.jbof.test_jbof_redfish_client_cache import Jbof, close_async_clients
from middlewared.service import CallError
from middlewared.test.integration.fake_servers.es24n.model import Shelf
from middlewared.test.integration.fake_servers.es24n.server import FakeES24N

# Not the fake's default, so that a config reset changes it.
SITE_PASSWORD = "set-at-install"


class Jbofs(Jbof):
    """``Jbof``, with more rows that ``jbof.query`` returns and ``datastore.update`` writes by id.

    ``self.row`` is the first JBOF, for the shelf served by ``fake``; ``others`` are extra rows (see
    ``row_for``). Rewiring the shelves and attaching drives are mocked, as ``self.hardwire`` and
    ``self.attach``, so that tests can check they still run, and so is moving the enclosure label,
    as ``self.move_label``.
    """

    def __init__(self, fake, monkeypatch, *others, **changes):
        super().__init__(fake, monkeypatch, **({"description": "shelf 1"} | changes))
        self.rows = {self.row["id"]: self.row} | {other["id"]: other for other in others}
        self.middleware["jbof.query"] = Mock(side_effect=lambda *args: [dict(row) for row in self.rows.values()])
        self.middleware["jbof.hardwire_shelves"] = self.hardwire = AsyncMock(return_value=[])
        self.middleware["jbof.attach_drives"] = self.attach = AsyncMock()
        self.middleware["enclosure.label.move"] = self.move_label = AsyncMock()

    def _datastore_update(self, datastore, id_, new, options):
        self.rows[id_] = dict(new)
        if id_ == self.row["id"]:
            self.row = self.rows[id_]

    async def reapply_config(self):
        # Unwrapped to skip the API wrapper, as Jbof.update does.
        return await JBOFService.reapply_config.__wrapped__(self.service)


def row_for(fake, id_, uuid=None):
    """A JBOF row for the shelf served by ``fake``, as ``jbof.create`` would have stored it."""
    ip1, ip2 = fake.mgmt_ips
    return {
        "id": id_,
        "index": id_ - 1,
        "description": f"shelf {id_}",
        "uuid": uuid or fake.shelf.uuid,
        "mgmt_ip1": ip1,
        "mgmt_ip2": ip2,
        "mgmt_username": "Admin",
        "mgmt_password": fake.shelf.password,
    }


@pytest.fixture
def fake(monkeypatch):
    # Start from empty caches and leave them that way.
    monkeypatch.setattr(RedfishClient, "client_cache", {})
    monkeypatch.setattr(AsyncRedfishClient, "client_cache", {})
    monkeypatch.setattr(es24n, "get_sys_class_nvme", lambda: {})
    with FakeES24N(Shelf(drives=2)) as fake:
        fake.shelf.set_password(SITE_PASSWORD)
        yield fake


@pytest.fixture
def other_fake():
    """A second shelf, for a second JBOF or for a mgmt IP that points at the wrong shelf."""
    with FakeES24N(Shelf(drives=2)) as other:
        other.shelf.set_password(SITE_PASSWORD)
        yield other


@pytest.mark.asyncio
async def test_reset_shelf_gets_new_uuid(fake, monkeypatch):
    """The case this is for: after a config reset, the JBOF takes the shelf's new UUID."""
    jbof = Jbofs(fake, monkeypatch)
    old_uuid = fake.shelf.uuid
    # A client cached under the old UUID, as the enclosure view and the JBOF alert leave behind.
    stale = await jbof.async_client()
    assert await stale.chassis()

    # A config reset gives the shelf a new UUID and the default password. Support then sets the
    # shelf up again as it was, which includes the password TrueNAS has stored.
    fake.shelf.reset()
    fake.shelf.set_password(jbof.row["mgmt_password"])
    await jbof.reapply_config()
    try:
        assert fake.shelf.uuid != old_uuid
        assert jbof.row["uuid"] == fake.shelf.uuid
        # The client cached under the old UUID is dropped and closed, so nothing keeps using it.
        assert old_uuid not in AsyncRedfishClient.client_cache
        assert not stale._sessions
        # Then the shelf is rewired and its drives attached, as before.
        jbof.hardwire.assert_awaited_once()
        jbof.attach.assert_awaited_once()

        # The enclosure view finds the shelf again under the UUID now stored, which is what the
        # JBOF alert matches the JBOF against.
        [enclosure] = await jbof_enclosures.map_jbof([dict(jbof.row)])
        assert enclosure["id"] == fake.shelf.uuid
    finally:
        await close_async_clients()


@pytest.mark.asyncio
async def test_enclosure_label_moves_with_the_uuid(fake, monkeypatch):
    """A user's label for the shelf's enclosure is kept.

    Enclosure labels are stored against the enclosure id, which is the JBOF's UUID. Without moving
    it, the label would be left behind under the old UUID and the shelf would lose it.
    """
    jbof = Jbofs(fake, monkeypatch)
    old_uuid = fake.shelf.uuid
    fake.shelf.reset()
    fake.shelf.set_password(jbof.row["mgmt_password"])
    try:
        await jbof.reapply_config()
        jbof.move_label.assert_awaited_once_with(old_uuid, fake.shelf.uuid)
    finally:
        await close_async_clients()


@pytest.mark.asyncio
async def test_unchanged_uuid_keeps_row_and_clients(fake, monkeypatch):
    """The usual case, such as after an IOM replacement that keeps the UUID: nothing is written or dropped."""
    jbof = Jbofs(fake, monkeypatch)
    redfish = await jbof.async_client()
    try:
        await jbof.reapply_config()
        jbof.middleware["datastore.update"].assert_not_called()
        jbof.move_label.assert_not_awaited()
        assert AsyncRedfishClient.client_cache[fake.shelf.uuid] is redfish
        jbof.hardwire.assert_awaited_once()
        # Drives are attached with retries, since the JBOF has usually been unreachable.
        [(schema, _verrors, retries)] = [c.args for c in jbof.attach.await_args_list]
        assert (schema, retries) == ("jbof.reapply_config", 2)
    finally:
        await close_async_clients()


@pytest.mark.asyncio
async def test_login_is_required(fake, monkeypatch):
    """A shelf that the stored credentials can't log in to is not taken as the JBOF.

    The service root, which holds the UUID, needs no login. Requiring one means that some other
    Redfish device at the JBOF's mgmt IPs can't change its UUID.
    """
    # Reset, but not set up again: the shelf has the default password, not the stored one.
    jbof = Jbofs(fake, monkeypatch)
    old_uuid = fake.shelf.uuid
    fake.shelf.reset()

    with pytest.raises(CallError, match=r"JBOF 'shelf 1' .*: unable to read its UUID"):
        await jbof.reapply_config()
    # The JBOF is left as it was.
    assert jbof.row["uuid"] == old_uuid
    jbof.middleware["datastore.update"].assert_not_called()
    # Rewiring and attaching drives still run, as they did before the UUID check existed. They are
    # reported separately if they fail.
    jbof.hardwire.assert_awaited_once()
    jbof.attach.assert_awaited_once()


@pytest.mark.asyncio
async def test_mgmt_ip2_must_be_the_same_shelf(fake, other_fake, monkeypatch):
    """Both mgmt IPs must reach the same shelf, as ``jbof.create`` and ``jbof.update`` require.

    Here mgmt_ip2 has ended up on a different shelf. Only mgmt_ip1 is logged in to, so this check
    is what notices.
    """
    jbof = Jbofs(fake, monkeypatch, mgmt_ip2=other_fake.mgmt_ips[0])
    old_uuid = fake.shelf.uuid
    fake.shelf.reset()
    fake.shelf.set_password(jbof.row["mgmt_password"])

    with pytest.raises(CallError, match="reports a different UUID than"):
        await jbof.reapply_config()
    assert jbof.row["uuid"] == old_uuid


@pytest.mark.asyncio
async def test_uuid_of_another_jbof_is_refused(fake, other_fake, monkeypatch):
    """A UUID stored for another JBOF is refused, because a JBOF's UUID must be unique.

    This is what happens if two shelves' mgmt IPs are swapped: each reports the other's UUID.
    """
    # The first shelf now reports the UUID stored for the second JBOF.
    other = row_for(other_fake, 2)
    jbof = Jbofs(fake, monkeypatch, other)
    old_uuid = fake.shelf.uuid
    fake.shelf.replace(uuid=other["uuid"])

    with pytest.raises(CallError, match=rf"JBOF 'shelf 1' .*: reports UUID {other['uuid']}, which another JBOF"):
        await jbof.reapply_config()
    # Neither JBOF changes. The second shelf still reports its own UUID, so it needs nothing.
    assert jbof.rows[1]["uuid"] == old_uuid
    assert jbof.rows[2] == other


@pytest.mark.asyncio
async def test_uuid_reported_by_two_shelves_is_refused(fake, other_fake, monkeypatch):
    """A new UUID that two shelves report is refused for both, since there is no telling which is right."""
    other = row_for(other_fake, 2)
    jbof = Jbofs(fake, monkeypatch, other)
    old_uuids = (fake.shelf.uuid, other_fake.shelf.uuid)
    fake.shelf.replace(uuid="00000000-0000-4000-8000-00000000abcd")
    other_fake.shelf.replace(uuid="00000000-0000-4000-8000-00000000abcd")

    with pytest.raises(CallError) as e:
        await jbof.reapply_config()
    assert "JBOF 'shelf 1'" in e.value.errmsg
    assert "JBOF 'shelf 2'" in e.value.errmsg
    assert (jbof.rows[1]["uuid"], jbof.rows[2]["uuid"]) == old_uuids


@pytest.mark.asyncio
async def test_other_jbofs_are_still_refreshed(fake, other_fake, monkeypatch):
    """A shelf that fails doesn't stop the others: each JBOF is checked on its own, and the errors come at the end."""
    # Both shelves are reset, but only the second is set up again, so the first can't be logged in to.
    other = row_for(other_fake, 2)
    jbof = Jbofs(fake, monkeypatch, other)
    fake.shelf.reset()
    other_fake.shelf.reset()
    other_fake.shelf.set_password(other["mgmt_password"])

    try:
        with pytest.raises(CallError, match="JBOF 'shelf 1'") as e:
            await jbof.reapply_config()
        # The error is about the first shelf only, and the second still gets its new UUID.
        assert "JBOF 'shelf 2'" not in e.value.errmsg
        assert jbof.rows[2]["uuid"] == other_fake.shelf.uuid
    finally:
        await close_async_clients()


@pytest.mark.asyncio
async def test_hardwire_failures_are_reported(fake, monkeypatch):
    """A shelf that can't be rewired is reported to the caller. Before, it was only logged."""
    jbof = Jbofs(fake, monkeypatch)
    # Use the real hardwire_shelves, with the per-shelf step failing.
    jbof.middleware["jbof.hardwire_shelf"] = Mock(side_effect=CallError("no route to the shelf"))
    jbof.middleware["jbof.hardwire_shelves"] = jbof.service.hardwire_shelves

    with pytest.raises(CallError, match="JBOF 'shelf 1' .*: failed to hardwire: .*no route to the shelf"):
        await jbof.reapply_config()
    # Drives are still attached, as before.
    jbof.attach.assert_awaited_once()
