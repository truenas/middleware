import time

from middlewared.service_exception import ValidationErrors
from middlewared.test.integration.assets.system_general import http_server_settings
from middlewared.test.integration.utils import call, host, url
import pytest
import requests


@pytest.mark.parametrize(
    "path,status_code,location",
    [
        ("/", 302, "/ui/"),
        ("/ui", 301, "/ui/"),
        ("/api/docs", 302, "/api/docs/current"),
    ],
)
def test_redirect_is_relative(path, status_code, location):
    r = requests.get(url() + path, allow_redirects=False, timeout=10)

    assert r.status_code == status_code
    assert r.headers["Location"] == location


@pytest.mark.parametrize(
    "redirect_host,location",
    [
        (None, "https://{ip}:443/files?name=a"),
        ("nas.example.com", "https://nas.example.com:443/files?name=a"),
        ("192.0.2.10", "https://192.0.2.10:443/files?name=a"),
        ("2001:db8::10", "https://[2001:db8::10]:443/files?name=a"),
    ],
)
def test_https_redirect(redirect_host, location):
    try:
        with http_server_settings({"ui_httpsredirect": True, "ui_httpsredirect_host": redirect_host}):
            assert call("system.general.config")["ui_httpsredirect_host"] == redirect_host

            call("system.general.ui_restart", 0)
            time.sleep(10)

            r = requests.get(url() + "/files?name=a", allow_redirects=False, timeout=10)
    finally:
        call("system.general.ui_restart", 0)
        time.sleep(10)

    assert r.status_code == 307
    assert r.headers["Location"] == location.format(ip=host().ip)


@pytest.mark.parametrize("redirect_host", ["nas.example.com;", "nas example.com", "nas.example.com/ui", ""])
def test_https_redirect_host_invalid(redirect_host):
    with pytest.raises(ValidationErrors) as ve:
        call("system.general.update", {"ui_httpsredirect_host": redirect_host})

    assert ve.value.errors[0].attribute == "general_settings.ui_httpsredirect_host"
