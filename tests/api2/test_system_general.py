import contextlib
import os

import pytest

from auto_config import ha

from middlewared.service_exception import CallError, ValidationErrors
from middlewared.test.integration.assets.crypto import imported_certificate, ui_certificate
from middlewared.test.integration.utils import call, ssh
from middlewared.test.integration.utils.client import truenas_server
from middlewared.test.integration.utils.pytest import enterprise_test, non_enterprise_test


def ui_ip():
    # `get_ui_urls` lists only static addresses on HA, so the UI is reachable on the VIP, not on the node address.
    if ha:
        return os.environ["virtual_ip"]
    return truenas_server.ip


@contextlib.contextmanager
def general_settings(settings):
    config = call("system.general.config")
    original = {key: config[key] for key in settings}
    if "usage_collection" in original and not config["usage_collection_is_set"]:
        original["usage_collection"] = None
    call("system.general.update", settings)
    try:
        yield
    finally:
        call("system.general.update", original)


@contextlib.contextmanager
def datastore_settings(columns):
    config = call("datastore.config", "system.settings")
    call("datastore.update", "system.settings", config["id"], columns)
    try:
        yield
    finally:
        call("datastore.update", "system.settings", config["id"], {key: config[key] for key in columns})


def test_setting_timezone():
    assert "America/New_York" in call("system.general.timezone_choices")
    timezone = "America/New_York"
    if call("system.general.config")["timezone"] == timezone:
        timezone = "Europe/Berlin"

    with general_settings({"timezone": timezone}):
        assert call("system.general.config")["timezone"] == timezone
        assert call("system.general.effective_timezone") == timezone
        assert ssh("timedatectl show -p Timezone").strip() == f"Timezone={timezone}"


def test_invalid_timezone_is_rejected():
    with pytest.raises(ValidationErrors) as ve:
        call("system.general.update", {"timezone": "Mars/Olympus_Mons"})

    assert ve.value.errors[0].attribute == "general_settings.timezone"
    assert ve.value.errors[0].errmsg == "Timezone not known. Please select a valid timezone."


def test_effective_timezone_falls_back_when_zone_is_missing():
    with datastore_settings({"stg_timezone": "Japan/Missing"}):
        assert call("system.general.effective_timezone") == "UTC"


def test_setting_kbdmap():
    assert call("system.general.kbdmap_choices")["de"] == "German"

    with general_settings({"kbdmap": "de"}):
        assert call("system.general.config")["kbdmap"] == "de"
        assert 'XKBLAYOUT="de,us"' in ssh("cat /etc/default/keyboard")

    assert 'XKBLAYOUT="us"' in ssh("cat /etc/default/keyboard")


def test_invalid_kbdmap_is_rejected():
    with pytest.raises(ValidationErrors) as ve:
        call("system.general.update", {"kbdmap": "klingon"})

    assert ve.value.errors[0].attribute == "general_settings.kbdmap"
    assert ve.value.errors[0].errmsg == "Please enter a valid keyboard layout"


def test_ui_ports_must_differ():
    with pytest.raises(ValidationErrors) as ve:
        call("system.general.update", {"ui_port": 8443, "ui_httpsport": 8443})

    assert ve.value.errors[0].attribute == "general_settings.ui_port"
    assert ve.value.errors[0].errmsg == 'Must be different from "ui_httpsport"'


def test_ui_httpsport_in_use_is_rejected():
    with pytest.raises(ValidationErrors) as ve:
        call("system.general.update", {"ui_httpsport": 22})

    assert ve.value.errors[0].attribute == "general_settings.ui_httpsport"
    assert "22" in ve.value.errors[0].errmsg


def test_ui_addresses_must_belong_to_this_machine():
    with pytest.raises(ValidationErrors) as ve:
        call("system.general.update", {
            "ui_address": ["0.0.0.0", "10.255.255.1"],
            "ui_v6address": ["::", "fd00::1"],
        })

    assert [(e.attribute, e.errmsg) for e in ve.value.errors] == [
        ("general_settings.ui_address", "10.255.255.1 ipv4 address is not associated with this machine"),
        ("general_settings.ui_v6address", "fd00::1 ipv6 address is not associated with this machine"),
        ("general_settings.ui_address", 'When "0.0.0.0" has been selected, selection of other addresses is not allowed'),
        ("general_settings.ui_v6address", 'When "::" has been selected, selection of other addresses is not allowed'),
    ]


def test_unknown_ui_certificate_is_rejected():
    with pytest.raises(ValidationErrors) as ve:
        call("system.general.update", {"ui_certificate": 999999})

    assert ve.value.errors[0].attribute == "general_settings.ui_certificate"
    assert ve.value.errors[0].errmsg == "Please specify a valid certificate which exists in the system"


def test_switching_ui_certificate():
    with imported_certificate("ui_switch_test") as cert:
        with general_settings({"ui_certificate": cert["id"]}):
            config = call("system.general.config")
            assert config["ui_certificate"] == cert["id"]
            assert config["ui_certificate_name"] == "ui_switch_test"
            assert call("certificate.get_attachments", cert["id"]) == ["UI Service"]
            assert call("system.general.ui_certificate_choices")[str(cert["id"])] == "ui_switch_test"

        assert call("certificate.get_attachments", cert["id"]) == []


def test_usage_collection_and_https_redirect_toggle():
    with general_settings({"usage_collection": False, "ui_httpsredirect": True}):
        config = call("system.general.config")
        assert config["usage_collection"] is False
        assert config["usage_collection_is_set"] is True
        assert config["ui_httpsredirect"] is True

    with general_settings({"usage_collection": None}):
        config = call("system.general.config")
        assert config["usage_collection"] is True
        assert config["usage_collection_is_set"] is False


@enterprise_test
def test_ds_auth_can_be_enabled_with_a_license():
    with general_settings({"ds_auth": True}):
        assert call("system.general.config")["ds_auth"] is True


@non_enterprise_test
def test_ds_auth_requires_a_license():
    with pytest.raises(ValidationErrors) as ve:
        call("system.general.update", {"ds_auth": True})

    assert ve.value.errors[0].attribute == "general_settings.ds_auth"
    assert ve.value.errors[0].errmsg == (
        "Directory services authentication for UI and API access requires an Enterprise license."
    )


def test_choices():
    assert call("system.general.ui_address_choices")["0.0.0.0"] == "0.0.0.0"
    assert call("system.general.ui_v6address_choices")["::"] == "::"
    assert call("system.general.ui_httpsprotocols_choices") == {
        "TLSv1": "TLSv1", "TLSv1.1": "TLSv1.1", "TLSv1.2": "TLSv1.2", "TLSv1.3": "TLSv1.3",
    }
    assert call("system.general.country_choices")["US"] == "United States"
    config = call("system.general.config")
    choices = call("system.general.ui_certificate_choices")
    assert choices[str(config["ui_certificate"])] == config["ui_certificate_name"]


def test_ui_urls_with_certificate():
    config = call("system.general.config")
    assert call("system.general.local_url") == f"https://127.0.0.1:{config['ui_httpsport']}"
    urls = call("system.general.get_ui_urls")
    assert f"http://{ui_ip()}" in urls
    assert f"https://{ui_ip()}" in urls


def test_ui_urls_without_certificate():
    with ui_certificate(None):
        assert call("system.general.local_url") == "http://127.0.0.1:80"
        urls = call("system.general.get_ui_urls")
        assert f"http://{ui_ip()}" in urls
        assert not any(url.startswith("https://") for url in urls)


def test_ui_bound_to_one_address():
    with datastore_settings({"stg_guiaddress": [truenas_server.ip]}):
        assert call("system.general.local_url") == f"https://{truenas_server.ip}:443"
        webui_ports = [p for p in call("port.get_in_use") if p["namespace"] == "system.general"]
        assert webui_ports[0]["ports"] == [[truenas_server.ip, 80], ["::", 80], [truenas_server.ip, 443], ["::", 443]]


def test_ui_urls_with_custom_ports():
    with datastore_settings({"stg_guiport": 8080, "stg_guihttpsport": 8443}):
        urls = call("system.general.get_ui_urls")
        assert f"http://{ui_ip()}:8080" in urls
        assert f"https://{ui_ip()}:8443" in urls


def test_local_url_fails_for_unreachable_address():
    with datastore_settings({"stg_guiaddress": ["10.255.255.1"]}):
        with pytest.raises(CallError) as ce:
            call("system.general.local_url")

    assert ce.value.errmsg.startswith("Unable to connect to any of the specified UI addresses:\n10.255.255.1: ")


def test_checkin_without_pending_changes():
    assert call("system.general.checkin_waiting") is None
    assert call("system.general.checkin") is None
    assert call("system.general.rollback") is None
