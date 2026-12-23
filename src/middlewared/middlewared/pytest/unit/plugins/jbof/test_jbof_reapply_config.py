"""``jbof.reapply_config`` stores the UUID a reset or replaced shelf now reports.

The shelf at a JBOF's mgmt IPs, reached with the stored credentials, is that JBOF. Runs
``jbof.reapply_config`` with truenas_pyenclosure against the fake ES24N; rewiring the shelf and
attaching drives are mocked.
"""

from unittest.mock import AsyncMock, Mock

import pytest

from middlewared.pytest.unit.plugins.jbof.fake_jbof import Jbofs, row_for
from middlewared.service import CallError


def make_jbofs(fake, *others, **changes):
    """A JBOF for the shelf served by ``fake``, and ``others``, which are more rows.

    Rewiring the shelves and attaching drives are mocked, as ``hardwire`` and ``attach``, so that tests can check they
    still run.
    """
    jbof = Jbofs(row_for(fake, **changes), *others)
    jbof.middleware["jbof.hardwire_shelves"] = jbof.hardwire = AsyncMock(return_value=[])
    jbof.middleware["jbof.attach_drives"] = jbof.attach = AsyncMock()
    jbof.move_label = jbof.middleware["enclosure.label.move"]
    return jbof


@pytest.mark.asyncio
async def test_reset_shelf_gets_new_uuid(fake):
    """The case this is for: after a config reset, the JBOF takes the shelf's new UUID."""
    jbof = make_jbofs(fake)
    old_uuid = fake.shelf.uuid

    # A config reset gives the shelf a new UUID and the default password. Support then sets the
    # shelf up again as it was, which includes the password TrueNAS has stored.
    fake.shelf.reset()
    fake.shelf.set_password(jbof.row["mgmt_password"])
    await jbof.reapply_config()
    assert fake.shelf.uuid != old_uuid
    assert jbof.row["uuid"] == fake.shelf.uuid
    # Then the shelf is rewired and its drives attached, as before.
    jbof.hardwire.assert_awaited_once()
    jbof.attach.assert_awaited_once()


@pytest.mark.asyncio
async def test_enclosure_label_moves_with_the_uuid(fake):
    """A user's label for the shelf's enclosure is kept.

    Enclosure labels are stored against the enclosure id, which is the JBOF's UUID. Without moving
    it, the label would be left behind under the old UUID and the shelf would lose it.
    """
    jbof = make_jbofs(fake)
    old_uuid = fake.shelf.uuid
    fake.shelf.reset()
    fake.shelf.set_password(jbof.row["mgmt_password"])
    await jbof.reapply_config()
    jbof.move_label.assert_called_once_with(old_uuid, fake.shelf.uuid)


@pytest.mark.asyncio
async def test_unchanged_uuid_keeps_row(fake):
    """The usual case, such as after an IOM replacement that keeps the UUID: nothing is written."""
    jbof = make_jbofs(fake)
    await jbof.reapply_config()
    jbof.middleware["datastore.update"].assert_not_called()
    jbof.move_label.assert_not_called()
    jbof.hardwire.assert_awaited_once()
    # Drives are attached with retries, since the JBOF has usually been unreachable.
    [(schema, _verrors, retries)] = [c.args for c in jbof.attach.await_args_list]
    assert (schema, retries) == ("jbof.reapply_config", 2)


@pytest.mark.asyncio
async def test_login_is_required(fake):
    """A shelf that the stored credentials can't log in to is not taken as the JBOF.

    The service root, which holds the UUID, needs no login. Requiring one means that some other
    Redfish device at the JBOF's mgmt IPs can't change its UUID.
    """
    # Reset, but not set up again: the shelf has the default password, not the stored one.
    jbof = make_jbofs(fake)
    old_uuid = fake.shelf.uuid
    fake.shelf.reset()

    with pytest.raises(CallError, match=r"JBOF 'shelf 1' .*: unable to read its UUID: .* password is wrong"):
        await jbof.reapply_config()
    # The JBOF is left as it was.
    assert jbof.row["uuid"] == old_uuid
    jbof.middleware["datastore.update"].assert_not_called()
    # Rewiring and attaching drives still run, as they did before the UUID check existed. They are
    # reported separately if they fail.
    jbof.hardwire.assert_awaited_once()
    jbof.attach.assert_awaited_once()


@pytest.mark.asyncio
async def test_mgmt_ip2_must_be_the_same_shelf(fake, other_fake):
    """Both mgmt IPs must reach the same shelf, as ``jbof.create`` and ``jbof.update`` require.

    Here mgmt_ip2 has ended up on a different shelf, which accepts the same password.
    """
    jbof = make_jbofs(fake, mgmt_ip2=other_fake.mgmt_ips[0])
    old_uuid = fake.shelf.uuid
    fake.shelf.reset()
    fake.shelf.set_password(jbof.row["mgmt_password"])

    with pytest.raises(CallError, match="reports a different UUID than"):
        await jbof.reapply_config()
    assert jbof.row["uuid"] == old_uuid


@pytest.mark.asyncio
async def test_uuid_of_another_jbof_is_refused(fake, other_fake):
    """A UUID stored for another JBOF is refused, because a JBOF's UUID must be unique.

    This is what happens if two shelves' mgmt IPs are swapped: each reports the other's UUID.
    """
    # The first shelf now reports the UUID stored for the second JBOF.
    other = row_for(other_fake, 2)
    jbof = make_jbofs(fake, other)
    old_uuid = fake.shelf.uuid
    fake.shelf.replace(uuid=other["uuid"])

    with pytest.raises(CallError, match=rf"JBOF 'shelf 1' .*: reports UUID {other['uuid']}, which another JBOF"):
        await jbof.reapply_config()
    # Neither JBOF changes. The second shelf still reports its own UUID, so it needs nothing.
    assert jbof.rows[1]["uuid"] == old_uuid
    assert jbof.rows[2] == other


@pytest.mark.asyncio
async def test_uuid_reported_by_two_shelves_is_refused(fake, other_fake):
    """A new UUID that two shelves report is refused for both, since there is no telling which is right."""
    other = row_for(other_fake, 2)
    jbof = make_jbofs(fake, other)
    old_uuids = (fake.shelf.uuid, other_fake.shelf.uuid)
    fake.shelf.replace(uuid="00000000-0000-4000-8000-00000000abcd")
    other_fake.shelf.replace(uuid="00000000-0000-4000-8000-00000000abcd")

    with pytest.raises(CallError) as e:
        await jbof.reapply_config()
    assert "JBOF 'shelf 1'" in e.value.errmsg
    assert "JBOF 'shelf 2'" in e.value.errmsg
    assert (jbof.rows[1]["uuid"], jbof.rows[2]["uuid"]) == old_uuids


@pytest.mark.asyncio
async def test_other_jbofs_are_still_refreshed(fake, other_fake):
    """A shelf that fails doesn't stop the others: each JBOF is checked on its own, and the errors come at the end."""
    # Both shelves are reset, but only the second is set up again, so the first can't be logged in to.
    other = row_for(other_fake, 2)
    jbof = make_jbofs(fake, other)
    fake.shelf.reset()
    other_fake.shelf.reset()
    other_fake.shelf.set_password(other["mgmt_password"])

    with pytest.raises(CallError, match="JBOF 'shelf 1'") as e:
        await jbof.reapply_config()
    # The error is about the first shelf only, and the second still gets its new UUID.
    assert "JBOF 'shelf 2'" not in e.value.errmsg
    assert jbof.rows[2]["uuid"] == other_fake.shelf.uuid


@pytest.mark.asyncio
async def test_hardwire_failures_are_reported(fake):
    """A shelf that can't be rewired is reported to the caller. Before, it was only logged."""
    jbof = make_jbofs(fake)
    # Use the real hardwire_shelves, with the per-shelf step failing.
    jbof.middleware["jbof.hardwire_shelf"] = Mock(side_effect=CallError("no route to the shelf"))
    jbof.middleware["jbof.hardwire_shelves"] = jbof.wiring.hardwire_shelves

    with pytest.raises(CallError, match="JBOF 'shelf 1' .*: failed to hardwire: .*no route to the shelf"):
        await jbof.reapply_config()
    # Drives are still attached, as before.
    jbof.attach.assert_awaited_once()
