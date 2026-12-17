import pytest
from truenas_api_client import ValidationErrors as ClientValidationErrors

from middlewared.service_exception import ValidationErrors
from middlewared.test.integration.assets.entitlements import entitled
from middlewared.test.integration.assets.pool import dataset
from middlewared.test.integration.assets.smb import smb_share
from middlewared.test.integration.utils import call, mock

REASON = "The system dataset must not reside on the boot pool."


@pytest.fixture
def spotlight():
    protocols = call("smb.config")["search_protocols"]
    # The TrueSearch daemons ask for the entitlement if this update starts them.
    with mock("truesearch.unavailable_reasons", return_value=[]), entitled("TRUESEARCH"):
        call("smb.update", {"search_protocols": ["SPOTLIGHT"]})
    try:
        yield
    finally:
        call("smb.update", {"search_protocols": protocols})


def truesearch_alerts():
    return call("alert.run_source", "TruesearchUnavailable")


def test_turning_on_spotlight_is_refused_while_truesearch_cannot_run():
    assert "SPOTLIGHT" not in call("smb.config")["search_protocols"]
    with mock("truesearch.unavailable_reasons", return_value=[REASON]):
        with pytest.raises(ValidationErrors) as ve:
            call("smb.update", {"search_protocols": ["SPOTLIGHT"]})

    assert ve.value.errors[0].attribute == "smb_update.search_protocols"
    assert REASON in ve.value.errors[0].errmsg


def test_spotlight_that_is_on_is_not_checked_again(spotlight):
    with mock("truesearch.unavailable_reasons", return_value=[REASON]):
        call("smb.update", {"search_protocols": ["SPOTLIGHT"]})


def test_system_dataset_cannot_move_to_the_boot_pool_while_search_is_on(spotlight):
    pool = call("systemdataset.config")["pool"]
    boot_pool = call("boot.pool_name")
    assert pool != boot_pool

    try:
        with pytest.raises(ClientValidationErrors) as ve:
            call("systemdataset.update", {"pool": boot_pool}, job=True)
    finally:
        if call("systemdataset.config")["pool"] != pool:
            call("systemdataset.update", {"pool": pool}, job=True)

    assert any(
        error.attribute == "sysdataset_update.pool"
        and error.errmsg.startswith("TrueSearch cannot run with the system dataset on the boot pool.")
        and "SMB Spotlight search" in error.errmsg
        for error in ve.value.errors
    ), ve.value.errors


def test_alert_while_search_is_on_and_truesearch_cannot_run(spotlight):
    with dataset("truesearch_unavailable", {"share_type": "SMB"}) as ds:
        with smb_share(f"/mnt/{ds}", "tsunavailable"):
            with mock("truesearch.unavailable_reasons", return_value=[REASON]):
                (alert,) = truesearch_alerts()
                assert alert["args"] == {"reasons": REASON}

            with mock("truesearch.unavailable_reasons", return_value=[]):
                assert truesearch_alerts() == []


def test_no_alert_while_search_is_off():
    assert call("smb.config")["search_protocols"] == []
    assert call("webshare.config")["search"] is False
    with mock("truesearch.unavailable_reasons", return_value=[REASON]):
        assert truesearch_alerts() == []
