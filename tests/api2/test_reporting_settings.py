# The settings of reporting are the ones of metrics with other names. Why SSH: only the configuration file shows which
# settings the metrics service uses.
from contextlib import contextmanager
import json

import pytest

from middlewared.service_exception import InstanceNotFound, ValidationErrors
from middlewared.test.integration.assets.roles import common_checks
from middlewared.test.integration.utils import call, client, ssh

# The settings that have no effect
IGNORED = {"update_every": 1, "buffer_on_failures": 10, "send_names_instead_of_ids": True, "matching_charts": "*"}
ATTRIBUTES = {
    "exporter_type": "GRAPHITE",
    "destination_ip": "127.0.0.1",
    "destination_port": 42003,
    "prefix": "scale",
    "namespace": "test nas",
}


def daemon_settings():
    return json.loads(ssh("cat /etc/truenas_metrics.json"))


@pytest.fixture
def limits():
    """The limits before the test, which are set again after it."""
    before = call("metrics.config")
    try:
        yield before
    finally:
        call("metrics.update", {name: days for name, days in before.items() if name != "id"})


@contextmanager
def exporter(**kwargs):
    attributes = ATTRIBUTES | kwargs.pop("attributes", {})
    entry = call("reporting.exporters.create", {"name": "test", "enabled": False, "attributes": attributes, **kwargs})
    try:
        yield entry
    finally:
        call("metrics.exporters.delete", entry["id"])


def metrics_exporter(id_):
    return call("metrics.exporters.query", [["id", "=", id_]], {"get": True})


def test_config(limits):
    assert call("reporting.config") == {
        "id": limits["id"],
        "tier0_days": limits["keep_fine_days"],
        "tier1_days": limits["keep_5m_days"],
        "tier1_update_interval": 300,
    }


@pytest.mark.parametrize(
    "change,fine,five_minutes",
    [
        ({"tier0_days": 29}, 29, None),
        ({"tier1_days": 364}, None, 364),
        ({"tier0_days": 30, "tier1_days": 365}, 30, 365),
        ({"tier0_days": 31, "tier1_days": 366}, 30, 365),
        ({"tier0_days": 2**31, "tier1_days": 2**31}, 30, 365),
        ({"tier1_days": 1}, None, 7),
        ({"tier1_update_interval": 60}, None, None),
        ({}, None, None),
    ],
)
def test_update(limits, change, fine, five_minutes):
    fine, five_minutes = fine or limits["keep_fine_days"], five_minutes or limits["keep_5m_days"]
    config = call("reporting.update", change)
    assert config == {
        "id": limits["id"],
        "tier0_days": fine,
        "tier1_days": five_minutes,
        "tier1_update_interval": 300,
    }
    assert call("reporting.config") == config
    assert call("metrics.config") == limits | {"keep_fine_days": fine, "keep_5m_days": five_minutes}
    settings = daemon_settings()
    assert (settings["keep_fine_days"], settings["keep_5m_days"]) == (fine, five_minutes)


@pytest.mark.parametrize("setting", ["tier0_days", "tier1_days", "tier1_update_interval"])
def test_invalid_update(setting):
    with pytest.raises(ValidationErrors) as error:
        call("reporting.update", {setting: 0})
    assert [e.attribute for e in error.value.errors] == [f"reporting_update.{setting}"]


def test_create():
    with exporter(enabled=True) as entry:
        assert entry == {
            "id": entry["id"],
            "name": "test",
            "enabled": True,
            "attributes": ATTRIBUTES | IGNORED,
        }
        assert metrics_exporter(entry["id"]) == {
            "id": entry["id"],
            "name": "test",
            "enabled": True,
            "interval": 60,
            "collectors": [],
            "attributes": {
                "type": "GRAPHITE",
                "host": "127.0.0.1",
                "port": 42003,
                "prefix": "scale",
                "namespace": "test nas",
            },
        }
        assert [settings["name"] for settings in daemon_settings()["exporters"]] == ["test"]
    assert daemon_settings()["exporters"] == []


def test_ignored_settings():
    ignored = {
        "update_every": 10,
        "buffer_on_failures": 5,
        "send_names_instead_of_ids": False,
        "matching_charts": "cpu*",
    }
    with exporter(attributes=ignored) as entry:
        assert entry["attributes"] == ATTRIBUTES | IGNORED
        entry = call("reporting.exporters.update", entry["id"], {"attributes": ATTRIBUTES | ignored})
        assert entry["attributes"] == ATTRIBUTES | IGNORED


def test_update_keeps_the_settings_of_metrics():
    with exporter() as entry:
        id_ = entry["id"]
        before = call("metrics.exporters.update", id_, {"interval": 300, "collectors": ["cpu"]})
        assert call("reporting.exporters.get_instance", id_) == entry

        attributes = entry["attributes"] | {"destination_ip": "::1", "destination_port": 1, "prefix": ""}
        changed = call("reporting.exporters.update", id_, {"name": "other", "attributes": attributes})
        assert changed == entry | {"name": "other", "attributes": attributes}
        assert metrics_exporter(id_) == before | {
            "name": "other",
            "attributes": before["attributes"] | {"host": "::1", "port": 1, "prefix": ""},
        }

        assert call("reporting.exporters.update", id_, {"enabled": True}) == changed | {"enabled": True}
        [settings] = daemon_settings()["exporters"]
        assert (settings["interval"], settings["collectors"]) == (300, ["cpu"])
        assert call("reporting.exporters.update", id_, {"enabled": False}) == changed
        assert daemon_settings()["exporters"] == []


def test_query():
    with exporter() as entry, exporter(name="other", attributes={"destination_port": 2003}) as other:
        assert call("reporting.exporters.query") == [entry, other]
        assert call("reporting.exporters.query", [["name", "=", "other"]]) == [other]
        assert call("reporting.exporters.query", [["attributes.destination_port", "=", 42003]]) == [entry]
        assert call("reporting.exporters.query", [["attributes.update_every", "=", 1]], {"count": True}) == 2
        assert call("reporting.exporters.query", [["id", "=", entry["id"]]], {"get": True}) == entry
        assert call("reporting.exporters.query", [], {"select": ["name"]}) == [{"name": "test"}, {"name": "other"}]


def test_exporter_that_cannot_be_decrypted():
    with exporter() as entry, exporter(name="broken") as broken:
        [saved] = call("datastore.sql", f"SELECT attributes FROM metrics_exporters WHERE id = {broken['id']}")
        update = f"UPDATE metrics_exporters SET attributes = ? WHERE id = {broken['id']}"
        call("datastore.sql", update, "canary")
        try:
            assert call("reporting.exporters.query") == [entry]
            assert [row["id"] for row in call("metrics.exporters.query")] == [entry["id"]]
        finally:
            # An exporter that cannot be read cannot be deleted either
            call("datastore.sql", update, saved["attributes"])


def test_delete():
    entry = call("reporting.exporters.create", {"name": "test", "enabled": False, "attributes": ATTRIBUTES})
    assert call("reporting.exporters.delete", entry["id"]) is True
    assert call("metrics.exporters.query") == []


@pytest.mark.parametrize("method,args", [("get_instance", []), ("update", [{}]), ("delete", [])])
def test_unknown_exporter(method, args):
    with pytest.raises(InstanceNotFound, match="ReportingExports"):
        call(f"reporting.exporters.{method}", 2**31, *args)


@pytest.mark.parametrize(
    "change,attribute",
    [
        ({"name": "test"}, "name"),
        ({"name": ""}, "name"),
        ({"attributes": {"destination_ip": ""}}, "attributes.destination_ip"),
        ({"attributes": {"destination_port": 0}}, "attributes.destination_port"),
        ({"attributes": {"update_every": 0}}, "attributes.update_every"),
    ],
)
def test_invalid_exporter(change, attribute):
    with exporter(), exporter(name="other") as other:
        with pytest.raises(ValidationErrors) as error:
            with exporter(**{"name": "third", **change}):
                pass
        assert [e.attribute for e in error.value.errors] == [f"reporting_exporter_create.{attribute}"]

        if "attributes" in change:
            change = {"attributes": other["attributes"] | change["attributes"]}
        with pytest.raises(ValidationErrors) as error:
            call("reporting.exporters.update", other["id"], change)
        assert [e.attribute for e in error.value.errors] == [f"reporting_exporter_update.{attribute}"]


def test_exporter_schemas():
    [schema] = call("reporting.exporters.exporter_schemas")
    assert schema["key"] == "GRAPHITE"
    assert {attribute["_name_"]: attribute["_required_"] for attribute in schema["schema"]} == {
        "exporter_type": True,
        "destination_ip": True,
        "destination_port": True,
        "prefix": False,
        "namespace": True,
        **dict.fromkeys(IGNORED, False),
    }


@pytest.mark.parametrize("version", ["v25.10.0", "v27.0.0"])
def test_older_api(version):
    with client(version=version) as c:
        assert c.call("reporting.config") == call("reporting.config")
        entry = c.call("reporting.exporters.create", {"name": "test", "enabled": False, "attributes": ATTRIBUTES})
        try:
            assert entry["attributes"] == ATTRIBUTES | IGNORED
            assert c.call("reporting.exporters.query") == [entry]
        finally:
            assert c.call("reporting.exporters.delete", entry["id"]) is True


@pytest.mark.parametrize("role,valid", [("REPORTING_WRITE", True), ("REPORTING_READ", False)])
@pytest.mark.parametrize(
    "method,args",
    [
        ("reporting.update", [{"tier0_days": 0}]),
        ("reporting.exporters.create", [{}]),
        ("reporting.exporters.update", [2**31, {}]),
        ("reporting.exporters.delete", [2**31]),
    ],
)
def test_write_roles(unprivileged_user_fixture, method, args, role, valid):
    common_checks(unprivileged_user_fixture, method, role, valid, method_args=args)


def test_all_of_the_api_is_deprecated():
    docs = "/usr/share/middlewared/docs/v28.0.0"
    names = "api_methods_reporting.*.html api_events_reporting.*.html api_events_container.metrics.html"
    # A list of methods has no roles
    pages = set(ssh(f"cd {docs} && grep -l 'Required roles' {names}").split())
    marked = set(ssh(f"cd {docs} && grep -l 'scheduled to be removed in v29' {names}").split())

    assert {"api_methods_reporting.config.html", "api_events_reporting.exporters.query.html"} <= pages
    assert marked == pages
