import pytest

from middlewared.service_exception import ValidationErrors
from middlewared.test.integration.assets.entitlements import entitled
from middlewared.test.integration.utils import call


@pytest.fixture
def search():
    search = call("webshare.config")["search"]
    try:
        yield search
    finally:
        with entitled("TRUESEARCH"):
            call("webshare.update", {"search": search})


def test_enabling_search_is_rejected_without_truesearch_entitlement(search):
    call("webshare.update", {"search": False})
    with entitled("TRUESEARCH", False):
        with pytest.raises(ValidationErrors) as ve:
            call("webshare.update", {"search": True})

    assert ve.value.errors[0].attribute == "search"
    assert ve.value.errors[0].errmsg.startswith("Share indexing service is not available.")
    assert call("webshare.config")["search"] is False


def test_enabling_search_is_allowed_with_truesearch_entitlement(search):
    with entitled("TRUESEARCH"):
        assert call("webshare.update", {"search": True})["search"] is True

    assert call("webshare.config")["search"] is True


def test_search_that_is_on_is_not_checked_again(search):
    """Another setting can be saved while search is on and TrueSearch cannot run."""
    with entitled("TRUESEARCH"):
        call("webshare.update", {"search": True})

    with entitled("TRUESEARCH", False):
        passkey = call("webshare.config")["passkey"]
        assert call("webshare.update", {"passkey": passkey})["search"] is True
