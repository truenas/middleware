import pytest

from auto_config import pool_name
from middlewared.test.integration.assets.rdma_peer_vm import guest_image
from middlewared.test.integration.utils.server_setup import setup_server


def pytest_sessionstart(session):
    setup_server(static_ip=True)


@pytest.fixture(scope="module")
def rdma_peer_image():
    """The guest image for RDMA peer VMs (``assets/rdma_peer_vm.py``), built for each module that uses it.

    Every user goes through this fixture, so the image could be shared by a whole session by changing
    the scope, at the cost of keeping it on the test pool (several GB) until the session ends.
    """
    with guest_image(pool_name) as image:
        yield image
