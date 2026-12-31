import enum

import pytest

from middlewared.service_exception import CallError
from middlewared.test.integration.utils import client, session, url


class APIVersions(enum.Enum):
    FT = ("25.04.0", "25.04.1", "25.04.2",)
    GE = ("25.10.0", "25.10.1", "25.10.2", "25.10.3", "25.10.4", "25.10.5",)


# The API of the metrics service is new in this version
METRICS_VERSION = "28.0.0"


def get_api_versions():
    with session() as s:
        return s.get(f"{url()}/api/versions").json()


@pytest.fixture(scope="module", params=get_api_versions(), ids=lambda v: f"legacy_api_client={v}")
def legacy_api_client(request):
    with client(version=request.param) as c:
        yield c, c._ws.url.split("/")[-1].lstrip("v")


def get_methods(name: str | None = None):
    with client() as c:
        methods = c.call("core.get_methods")

    if name:
        return filter(lambda m: m.endswith(f".{name}"), methods)

    return methods


def get_filterable_methods():
    """`(name, is_job)` of the methods that accept `filters` and `options`, excluding the CRUD `query` methods."""
    with client() as c:
        methods = c.call("core.get_methods")

    return [
        (name, method["job"])
        for name, method in methods.items()
        if method["filterable"] and not name.endswith(".query")
    ]


@pytest.fixture(scope="module", params=get_methods("query"), ids=lambda m: f"query_method={m}")
def query_method(request):
    yield request.param


@pytest.fixture(scope="module", params=get_filterable_methods(), ids=lambda m: f"filterable_method={m[0]}")
def filterable_method(request):
    yield request.param


@pytest.fixture(scope="module", params=get_methods("config"), ids=lambda m: f"config_method={m}")
def config_method(request):
    yield request.param


@pytest.fixture(scope="module")
def misc_methods() -> list[tuple[tuple, str]]:
    """Add methods to this list to test calling them through previous API versions.

    `((method_name, method_args...), earliest_version_to_test)`

    Remove methods from this list if they are removed from the current API version.

    """
    return [
        (("fcport.status",), APIVersions.FT.value[0]),
        (("audit.query", {"query-options": {"count": True}}), APIVersions.GE.value[0]),
        (("webui.crypto.csr_profiles",), APIVersions.FT.value[0]),
        (("zfs.resource.query", {"properties": []}), APIVersions.GE.value[0]),
        (("metrics.query", {"collector": "cpu", "fields": ["idle"], "start": 1, "end": 2}), METRICS_VERSION),
    ]


@pytest.fixture(scope="module")
def misc_method_names(misc_methods) -> list[str]:
    return [m[0][0] for m in misc_methods]


def test_query_method(legacy_api_client, query_method, misc_method_names):
    client, version = legacy_api_client
    if query_method == "truesearch.query":
        # It is not the query method of a CRUD service. It requires a path that TrueSearch indexes.
        return

    # Methods that do not exist in the previous API versions
    _startswith = ("zfs.resource.",)
    if (
        version in APIVersions.FT.value
        and query_method in (
            "enclosure2.query",
            "vm.query",
            "vm.device.query",
        )
        or query_method.startswith(_startswith)
    ):
        return

    if query_method in misc_method_names:
        return

    if query_method == "metrics.exporters.query" and version < METRICS_VERSION:
        return

    if (
        version in APIVersions.FT.value + APIVersions.GE.value
        and query_method in (
            "audit.query",
            "certificate.query",
            "cloudsync.query",
            "container.query",
            "container.device.query",
            "disk.query",
            "dns.query",
            "interface.query",
            "ipmi.lan.query",
            "jbof.query",
            "kerberos.keytab.query",
            "kerberos.realm.query",
            "nvmet.host.query",
            "nvmet.host_subsys.query",
            "nvmet.namespace.query",
            "nvmet.port.query",
            "nvmet.port_subsys.query",
            "nvmet.subsys.query",
            "pool.query",
            "zpool.query",
            "pool.dataset.query",
            "pool.snapshot.query",
            "privilege.query",
            "replication.query",
            "rsynctask.query",
            "s3.accesskey.query",
            "service.query",
            "sharing.s3.query",
            "sharing.smb.query",
            "sharing.webshare.query",
            "tunable.query",
            "vmware.query",
        )
        or query_method.startswith(_startswith)
    ):
        return

    client.call(query_method)


def test_config_method(legacy_api_client, config_method):
    client, version = legacy_api_client
    if config_method == "app.config":
        # Not a ConfigService config method. Requires an argument.
        return

    if config_method == "metrics.config" and version < METRICS_VERSION:
        return

    if (
        version in APIVersions.FT.value
        and config_method in (
            "audit.config",
            "auth.twofactor.config",
            "directoryservices.config",
            "failover.config",
            "kerberos.config",
            "kmip.config",
            "lxc.config",
            "mail.config",
            "network.configuration.config",
            "nvmet.global.config",
            "replication.config.config",
            "s3.config",
            "ssh.config",
            "support.config",
            "system.advanced.config",
            "system.general.config",
            "systemdataset.config",
            "truecommand.config",
            "update.config",
            "ups.config",
            "webshare.config",
            "zfs.tier.config",
        )
    ):
        return

    if (
        version in APIVersions.GE.value
        and config_method in {
            "lxc.config",
            "s3.config",
            "webshare.config",
            "zfs.tier.config",
        }
    ):
        return

    client.call(config_method)


def test_filterable_method(legacy_api_client, filterable_method, misc_method_names):
    client, _ = legacy_api_client
    name, is_job = filterable_method
    if name in misc_method_names:
        return

    # A plain call of a job returns the ID of the job and not its result
    assert isinstance(client.call(name, [], {"limit": 1}, job=is_job), list)


def test_misc_methods(legacy_api_client, misc_methods):
    """General test for calling any other methods using previous API versions."""
    client, version = legacy_api_client
    exceptions = []
    for args, vers in misc_methods:
        if version >= vers:
            try:
                client.call(*args)
            except Exception as exc:
                exceptions.append(CallError(f"method call: {args}, version: {vers}, error: {str(exc)}"))
    if exceptions:
        raise ExceptionGroup("One or more methods failed backwards compatibility", exceptions)
