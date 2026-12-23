"""The enclosure of a JBOF, with ``Enclosure2Service`` and truenas_pyenclosure against the fake ES24N.

After a config reset the shelf reports a new UUID, and TrueNAS keeps the old one until
``jbof.reapply_config`` stores the new one. In the meantime the enclosure must keep the stored UUID
as its id, because the UI passes that id back to set drive identify LEDs. The enclosure's dmi is the
UUID the shelf reports, and the JBOF alert reports the mismatch.
"""

from http.client import HTTPSConnection
from unittest.mock import Mock

import pytest
from truenas_pyenclosure import redfish

from middlewared.alert.source.jbof import JBOFAlertSource, JBOFUUIDMismatchAlert
from middlewared.plugins.enclosure_.enclosure2 import Enclosure2Service
from middlewared.plugins.jbof.redfish import RedfishClient
from middlewared.pytest.unit.plugins.jbof.test_jbof_redfish_client_cache import Jbof
from middlewared.service_exception import CallError, ValidationError
from middlewared.test.integration.fake_servers.es24n.model import Shelf
from middlewared.test.integration.fake_servers.es24n.server import FakeES24N

# Not the fake's default, so that a config reset changes it.
SITE_PASSWORD = "set-at-install"


def connect_to_fake(address, port, **kwargs):
    """Stand in for the connection of truenas_pyenclosure, which always uses port 443. The fake has another port."""
    host, _, fake_port = address.partition(":")
    return HTTPSConnection(host, int(fake_port), **kwargs)


@pytest.fixture
def fake(monkeypatch):
    monkeypatch.setattr(redfish, "HTTPSConnection", connect_to_fake)
    # Start from an empty cache and leave it that way.
    monkeypatch.setattr(RedfishClient, "client_cache", {})
    with FakeES24N(Shelf(drives=2)) as fake:
        fake.shelf.set_password(SITE_PASSWORD)
        yield fake


@pytest.fixture
def jbof(fake):
    jbof = Jbof(fake, description="shelf 1")
    # So that only the JBOFs are read, and not the enclosures of the system that runs the test.
    jbof.middleware["truenas.is_ix_hardware"] = Mock(return_value=False)
    jbof.enclosure2 = Enclosure2Service(jbof.middleware)
    jbof.enclosure2.logger = Mock()
    return jbof


def reset_and_set_up_again(jbof, fake):
    """A config reset, and the shelf set up again with the stored password, but jbof.reapply_config not run yet."""
    fake.shelf.reset()
    fake.shelf.set_password(jbof.row["mgmt_password"])


def set_light(jbof, slot, status):
    jbof.enclosure2.set_slot_status({"enclosure_id": jbof.row["uuid"], "slot": slot, "status": status})


def test_enclosure_keeps_stored_uuid_after_reset(jbof, fake):
    """The enclosure keeps its id, and identify LEDs keep working, until the new UUID is stored."""
    stored_uuid = fake.shelf.uuid
    reset_and_set_up_again(jbof, fake)
    assert fake.shelf.uuid != stored_uuid

    [enclosure] = jbof.enclosure2.map_jbof()
    assert enclosure["id"] == stored_uuid
    assert enclosure["dmi"] == fake.shelf.uuid
    assert {bay["original"]["enclosure_id"] for bay in enclosure["elements"]["Array Device Slot"].values()} == {
        stored_uuid
    }

    set_light(jbof, 3, "ON")
    assert fake.shelf.slot(3).identify
    set_light(jbof, 3, "OFF")
    assert not fake.shelf.slot(3).identify


@pytest.mark.asyncio
async def test_alert_reports_uuid_mismatch(jbof, fake):
    """The JBOF alert reports the mismatch, and not a communication failure as it used to."""
    stored_uuid = fake.shelf.uuid
    jbof.middleware["enclosure2.map_jbof"] = jbof.enclosure2.map_jbof
    alert_source = JBOFAlertSource(jbof.middleware)
    assert await alert_source.check() == []

    reset_and_set_up_again(jbof, fake)
    [alert] = await alert_source.check()
    assert alert.instance == JBOFUUIDMismatchAlert(
        desc="shelf 1",
        ip1=jbof.row["mgmt_ip1"],
        ip2=jbof.row["mgmt_ip2"],
        reported=fake.shelf.uuid,
        configured=stored_uuid,
    )

    # What jbof.reapply_config does.
    jbof.row["uuid"] = fake.shelf.uuid
    assert await alert_source.check() == []


def test_unreadable_jbof_does_not_hide_the_others(jbof, fake):
    """It is left out and logged once. It is logged again when it fails after it worked."""
    good, bad = dict(jbof.row), jbof.row | {"uuid": "bad", "description": "shelf 2", "mgmt_password": "wrong"}
    jbof.middleware["jbof.query"] = Mock(return_value=[bad, good])
    for _ in range(2):
        assert [enclosure["id"] for enclosure in jbof.enclosure2.map_jbof()] == [good["uuid"]]
    [message] = jbof.enclosure2.logger.warning.call_args_list
    assert message.args[1] == "shelf 2"

    jbof.middleware["jbof.query"] = Mock(return_value=[bad | {"mgmt_password": SITE_PASSWORD}])
    assert [enclosure["id"] for enclosure in jbof.enclosure2.map_jbof()] == ["bad"]
    jbof.middleware["jbof.query"] = Mock(return_value=[bad])
    assert jbof.enclosure2.map_jbof() == []
    assert jbof.enclosure2.logger.warning.call_count == 2


def test_second_mgmt_ip_is_optional(jbof):
    jbof.row["mgmt_ip2"] = None
    assert len(jbof.enclosure2.map_jbof()) == 1


def test_light_that_cannot_change(jbof):
    with pytest.raises(ValidationError, match="Slot 25 not found"):
        set_light(jbof, 25, "ON")
    jbof.row["mgmt_password"] = "wrong"
    with pytest.raises(CallError, match="Failed to change the light of slot 3"):
        set_light(jbof, 3, "ON")
    # The id must be that of a stored JBOF.
    jbof.middleware["jbof.query"] = Mock(return_value=[jbof.row | {"uuid": "other"}])
    with pytest.raises(ValidationError, match=f"Enclosure with id: {jbof.row['uuid']} not found"):
        set_light(jbof, 3, "ON")


def test_no_jbof(jbof):
    jbof.middleware["jbof.query"] = Mock(return_value=[])
    assert jbof.enclosure2.map_jbof() == []
