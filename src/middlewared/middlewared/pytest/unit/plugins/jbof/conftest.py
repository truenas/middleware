from unittest.mock import Mock

import pytest
from truenas_pyenclosure import redfish

from middlewared.plugins.jbof import wiring
from middlewared.pytest.unit.plugins.jbof.fake_jbof import SITE_PASSWORD, connect_to_fake
from middlewared.test.integration.fake_servers.es24n.model import Shelf
from middlewared.test.integration.fake_servers.es24n.server import FakeES24N


@pytest.fixture(autouse=True)
def connection(monkeypatch):
    monkeypatch.setattr(redfish, "HTTPSConnection", connect_to_fake)


@pytest.fixture
def sleep(monkeypatch):
    """Let the wiring code wait for nothing. Return the mock that gets the number of seconds of each wait."""
    time = Mock()
    monkeypatch.setattr(wiring, "time", time)
    return time.sleep


@pytest.fixture
def fake():
    """A shelf that serves its Redfish API."""
    with FakeES24N(Shelf(drives=2)) as fake:
        fake.shelf.set_password(SITE_PASSWORD)
        yield fake


@pytest.fixture
def other_fake():
    """A second shelf, for a second JBOF or for a mgmt IP that points at the wrong shelf."""
    with FakeES24N(Shelf(drives=2)) as other:
        other.shelf.set_password(SITE_PASSWORD)
        yield other
