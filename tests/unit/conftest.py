import pytest

from truenas_api_client import Client


@pytest.fixture(autouse=True)
def clear_rate_limit():
    with Client() as c:
        c.call("rate.limit.cache_clear")
