"""The S3 service's global configuration, the files it renders and the
verb each change costs. The daemon answers a reload request with whether
it took the files or wants a restart, and middleware acts on that, so
the tests watch the service's pid: a reload keeps it, a restart replaces
it."""

import contextlib
from configparser import RawConfigParser

import pytest
from middlewared.service_exception import ValidationErrors
from middlewared.test.integration.assets.account import user
from middlewared.test.integration.assets.entitlements import entitled
from middlewared.test.integration.utils import call, ssh

SERVICE = "s3"
BUCKETS_CONF = "/etc/truenas_s3/buckets.conf"
POLICIES_CONF = "/etc/truenas_s3/policies.conf"
CREDENTIALS_CONF = "/etc/truenas_s3/credentials.conf"
# The NTS server test_ntpserver_nts.py also talks to
LIVE_NTS_SERVER = "time.cloudflare.com"


def parse(path):
    parser = RawConfigParser(interpolation=None)
    parser.read_string(ssh(f"cat {path}"))
    return {section: dict(parser[section]) for section in parser.sections()}


def service():
    return call("service.query", [["service", "=", SERVICE]], {"get": True})


@contextlib.contextmanager
def running_service():
    assert call("service.control", "START", SERVICE, {"silent": False}, job=True)
    try:
        yield
    finally:
        call("service.control", "STOP", SERVICE, {"silent": False}, job=True)


@contextlib.contextmanager
def config(**changes):
    old = call("s3.config")
    call("s3.update", changes)
    try:
        yield
    finally:
        call("s3.update", {k: old[k] for k in changes})


@pytest.fixture
def plaintext():
    with config(require_tls=False):
        yield


def test_defaults():
    cfg = call("s3.config")
    assert cfg["listeners"] == []
    assert cfg["require_tls"] is True
    assert cfg["tls_min_version"] == "TLSv1.2"
    assert cfg["servers"] == 1
    assert cfg["certificate"] is None
    assert cfg["region"] == ""
    assert cfg["log_level"] == "NOTICE"
    assert cfg["default_audit"] == []
    assert cfg["default_audit_overflow"] == "DROP"
    assert cfg["global_grants"] == []
    assert "host_id" not in cfg and "owner_id_seed" not in cfg


def listener(address="0.0.0.0", port=9000, tls=False):
    return {"address": address, "port": port, "tls": tls}


def test_listener_validation():
    # the choices are the static addresses (the VIPs on HA), the loopbacks
    # and the wildcards; an address outside them is refused
    choices = call("s3.bindip_choices")
    assert {"0.0.0.0", "::", "127.0.0.1", "::1"} <= set(choices)

    for bad, message in (
        ([listener("203.0.113.7")], "valid ip address"),
        ([listener(f"203.0.113.{i}") for i in range(1, 10)], "at most 8"),
        ([listener(), listener()], "only be listed once"),
    ):
        with pytest.raises(ValidationErrors) as ve:
            call("s3.update", {"listeners": bad})
        assert message in ve.value.errors[0].errmsg, ve.value.errors


def test_servers_is_bounded_by_the_daemon_and_the_cpus():
    for bad in (0, 13):
        with pytest.raises(ValidationErrors):
            call("s3.update", {"servers": bad})
    cpus = int(ssh("nproc"))
    if cpus < 12:
        with pytest.raises(ValidationErrors) as ve:
            call("s3.update", {"servers": cpus + 1})
        assert f"at most {cpus}" in ve.value.errors[0].errmsg


def test_port_conflict_is_refused():
    with pytest.raises(ValidationErrors) as ve:
        call("s3.update", {"listeners": [listener(port=22)]})
    assert "used by" in ve.value.errors[0].errmsg


def test_region_is_a_region_shaped_name():
    """The value lands verbatim in a strict config file the daemon refuses
    whole, so only a region-shaped name — lowercase letters, digits,
    hyphens — may reach it."""
    for bad in ("US-EAST-1", "us east 1", "x\ny", "a" * 64):
        with pytest.raises(ValidationErrors):
            call("s3.update", {"region": bad})
    with config(region="eu-west-1"):
        assert call("s3.config")["region"] == "eu-west-1"


def test_rendered_files_on_start(plaintext):
    """Starting the service renders every file the daemon reads, with the
    identities generated once and the credentials file root-only."""
    with running_service():
        assert service()["state"] == "RUNNING"

        server = parse(BUCKETS_CONF)["server"]
        assert server["listen"] == "0.0.0.0:9000"
        assert "listen_tls" not in server
        assert len(server["host_id"]) == 36
        assert len(server["owner_id_seed"]) == 56
        assert server["log_level"] == "notice"
        assert "region" not in server
        assert "tls_cert" not in server

        # virtual-hosted addressing under the system's own names: the
        # hostname and, with a domain set, the fully qualified one
        net = call("network.configuration.config")
        host = (net.get("hostname_virtual") or net["hostname"]).lower()
        expected = f"{host}, {host}.{net['domain'].lower()}" if net["domain"] else host
        assert server["base_hosts"] == expected

        # the SOSAPI ModelName names the appliance release
        assert server["truenas_version"] == call("system.version_short")

        assert ssh(f"stat -c '%a %U' {CREDENTIALS_CONF}").strip() == "600 root"
        assert parse(POLICIES_CONF) == {}
        # the address is the daemon's to read, so the unit carries none
        assert "s3d 0.0.0.0" not in ssh("systemctl cat truenas_s3")
        assert ":9000" in ssh("ss -Hltn sport = :9000")

        # the identities never move
        call("s3.update", {"log_level": "INFO"})
        assert parse(BUCKETS_CONF)["server"]["host_id"] == server["host_id"]
        assert parse(BUCKETS_CONF)["server"]["owner_id_seed"] == server["owner_id_seed"]
        call("s3.update", {"log_level": "NOTICE"})


def test_reload_keeps_the_process_and_restart_replaces_it(plaintext):
    with running_service():
        pid = service()["pids"]
        assert pid

        with config(log_level="DEBUG"):
            assert parse(BUCKETS_CONF)["server"]["log_level"] == "debug"
            assert service()["pids"] == pid, "a log level change is a reload"

        with config(listeners=[listener(port=9001)]):
            assert parse(BUCKETS_CONF)["server"]["listen"] == "0.0.0.0:9001"
            assert service()["pids"] != pid, "a listener change is a restart"
            assert ":9001" in ssh("ss -Hltn sport = :9001")

        with config(region="us-east-1"):
            assert parse(BUCKETS_CONF)["server"]["region"] == "us-east-1"
            assert service()["state"] == "RUNNING"

        if int(ssh("nproc")) >= 2:
            pid = service()["pids"]
            with config(servers=2):
                assert parse(BUCKETS_CONF)["server"]["servers"] == "2"
                assert service()["pids"] != pid, "a thread count change is a restart"
                # every ring binds the address itself, under SO_REUSEPORT
                assert len(ssh("ss -Hltn sport = :9000").splitlines()) == 2


@contextlib.contextmanager
def nts_required():
    """`require_nts` set, over a live NTS server: the S3 service restarts
    once chronyd, restarted for each change, selects it again."""
    server = call("system.ntpserver.create", {"address": LIVE_NTS_SERVER, "nts": True})
    try:
        call("system.security.update", {"require_nts": True}, job=True)
        try:
            yield
        finally:
            call("system.security.update", {"require_nts": False}, job=True)
    finally:
        call("system.ntpserver.delete", server["id"])


def test_require_nts_follows_the_security_setting_and_restarts():
    """The daemon's clock check takes a time source without NTS unless the
    system security configuration requires NTS, and reads the key once, at
    start-up, so each change restarts the running service."""
    with running_service():
        assert parse(BUCKETS_CONF)["server"]["require_nts"] == "false"
        pid = service()["pids"]

        with nts_required():
            assert parse(BUCKETS_CONF)["server"]["require_nts"] == "true"
            assert service()["pids"] != pid, "a require_nts change is a restart"
            pid = service()["pids"]

        assert parse(BUCKETS_CONF)["server"]["require_nts"] == "false"
        assert service()["pids"] != pid, "and so is turning it off"


def test_global_grants_render_as_wildcard_rows():
    with user(
        {
            "username": "s3globaluser",
            "full_name": "global",
            "group_create": True,
            "password": "test1234",
        }
    ) as u:
        granted = {"principal_type": "USER", "xid": u["uid"], "access": "DENY", "name": "s3globaluser"}
        with config(global_grants=[{"principal_type": "USER", "xid": u["uid"], "access": "DENY"}]):
            assert call("s3.config")["global_grants"] == [granted]
            call("etc.generate", "truenas_s3")
            assert parse(POLICIES_CONF) == {
                'grant user "s3globaluser" "*"': {
                    "xid": str(u["uid"]),
                    "access": "deny",
                },
            }

            # an update elsewhere starts from the stored grants, not from
            # the request, and must carry them through as grants
            with config(log_level="INFO"):
                assert call("s3.config")["global_grants"] == [granted]
                call("etc.generate", "truenas_s3")
                assert 'grant user "s3globaluser" "*"' in parse(POLICIES_CONF)

        for bad, message in (
            (
                [{"principal_type": "EVERYONE", "xid": 5, "access": "READONLY"}],
                "not allowed",
            ),
            ([{"principal_type": "USER", "access": "READONLY"}], "required"),
            (
                [{"principal_type": "USER", "xid": 4294967000, "access": "READONLY"}],
                "No user",
            ),
            (
                [
                    {"principal_type": "USER", "xid": u["uid"], "access": "READONLY"},
                    {"principal_type": "USER", "xid": u["uid"], "access": "DENY"},
                ],
                "only be granted once",
            ),
        ):
            with pytest.raises(ValidationErrors) as ve:
                call("s3.update", {"global_grants": bad})
            assert message in ve.value.errors[0].errmsg


def test_audit_renders_when_licensed():
    with entitled("S3_AUDIT"):
        # CreateBucket and PutBucketAcl are the vocabulary's late joiners —
        # the bucket plane and the ACL four — and the default mask is the
        # only one that can select a create at all
        with config(
            default_audit=["GetObject", "PutObject", "CreateBucket", "PutBucketAcl"],
            default_audit_overflow="BACKPRESSURE",
        ):
            call("etc.generate", "truenas_s3")
            server = parse(BUCKETS_CONF)["server"]
            assert server["default_audit"] == "GetObject,PutObject,CreateBucket,PutBucketAcl"
            assert server["default_audit_overflow"] == "backpressure"

        # set semantics with the order kept: the daemon refuses a mask that
        # names an action twice, so a repeat is stored and rendered once
        with config(default_audit=["GetObject", "PutObject", "GetObject"]):
            assert call("s3.config")["default_audit"] == ["GetObject", "PutObject"]
            call("etc.generate", "truenas_s3")
            assert parse(BUCKETS_CONF)["server"]["default_audit"] == "GetObject,PutObject"


def test_audit_refused_when_unlicensed():
    with entitled("S3_AUDIT", False):
        with pytest.raises(ValidationErrors) as ve:
            call("s3.update", {"default_audit": "ALL"})
        assert "S3 audit logging" in ve.value.errors[0].errmsg
        call("etc.generate", "truenas_s3")
        assert "default_audit" not in parse(BUCKETS_CONF)["server"]


@contextlib.contextmanager
def imported_certificate(name):
    """A self-signed certificate of its own, imported as `name`."""
    # not a CA: openssl marks a bare -x509 request as one, which a service
    # certificate may not be
    ssh(
        f"openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj /CN={name} "
        "-addext basicConstraints=critical,CA:FALSE "
        f"-keyout /tmp/{name}.key -out /tmp/{name}.crt >/dev/null 2>&1"
    )
    cert = call(
        "certificate.create",
        {
            "name": name,
            "create_type": "CERTIFICATE_CREATE_IMPORTED",
            "certificate": ssh(f"cat /tmp/{name}.crt"),
            "privatekey": ssh(f"cat /tmp/{name}.key"),
        },
        job=True,
    )
    try:
        yield cert
    finally:
        call("certificate.delete", cert["id"], job=True)
        ssh(f"rm -f /tmp/{name}.crt /tmp/{name}.key")


def served_subject():
    return ssh("echo | openssl s_client -connect 127.0.0.1:9443 2>/dev/null | openssl x509 -noout -subject").strip()


def test_a_tls_listener_serves_beside_a_plaintext_one(plaintext):
    """The two doors of a multi-homed system: one address in the clear, one
    over TLS. With no certificate chosen the TLS door serves the UI's; a
    chosen one replaces it on a reload; the pair renders only beside a TLS
    listener."""
    ui_cert = call("certificate.get_instance", call("system.general.config")["ui_certificate"])
    with imported_certificate("s3-test-cert") as own, running_service():
        pid = service()["pids"]
        with config(listeners=[listener(), listener("127.0.0.1", 9443, tls=True)]):
            server = parse(BUCKETS_CONF)["server"]
            assert server["listen"] == "0.0.0.0:9000"
            assert server["listen_tls"] == "127.0.0.1:9443"
            assert server["tls_cert"] == ui_cert["certificate_path"]
            assert server["tls_key"] == ui_cert["privatekey_path"]
            assert service()["pids"] != pid, "a new listener is a restart"
            assert "<HostId>" in ssh("curl -sk https://127.0.0.1:9443/")
            assert "<HostId>" in ssh("curl -s http://127.0.0.1:9000/")
            assert "<Code>InvalidRequest</Code>" in ssh("curl -s --max-time 3 http://127.0.0.1:9443/ || true")
            assert ui_cert["common"] in served_subject()

            # a chosen certificate replaces the UI's in place
            pid = service()["pids"]
            with config(certificate=own["id"]):
                assert parse(BUCKETS_CONF)["server"]["tls_cert"] == own["certificate_path"]
                assert service()["pids"] == pid, "a different certificate is a reload"
                assert "s3-test-cert" in served_subject()
            assert parse(BUCKETS_CONF)["server"]["tls_cert"] == ui_cert["certificate_path"]
            assert ui_cert["common"] in served_subject()

            # and so does the UI certificate changing while the service follows it
            call("system.general.update", {"ui_certificate": own["id"]})
            try:
                assert parse(BUCKETS_CONF)["server"]["tls_cert"] == own["certificate_path"]
                assert service()["pids"] == pid, "the UI certificate moving is a reload"
                assert "s3-test-cert" in served_subject()
            finally:
                call("system.general.update", {"ui_certificate": ui_cert["id"]})
            assert ui_cert["common"] in served_subject()

            # a TLS-only deployment renders no plaintext listener at all:
            # the daemon's own default is plaintext on loopback, so the
            # render never leaves both keys out
            call("s3.update", {"listeners": [listener("127.0.0.1", 9443, tls=True)]})
            server = parse(BUCKETS_CONF)["server"]
            assert "listen" not in server
            assert server["listen_tls"] == "127.0.0.1:9443"
            assert server["tls_cert"] == ui_cert["certificate_path"]
            assert "<HostId>" in ssh("curl -sk https://127.0.0.1:9443/")
            assert "<HostId>" not in ssh("curl -s --max-time 3 http://127.0.0.1:9000/ || true")

            # a plaintext-only deployment renders no pair even with a
            # certificate chosen, and still holds the certificate against
            # deletion
            with config(certificate=own["id"]):
                call("s3.update", {"listeners": [listener()]})
                server = parse(BUCKETS_CONF)["server"]
                assert "listen_tls" not in server and "tls_cert" not in server
                with pytest.raises(Exception, match="in use|attach|S3"):
                    call("certificate.delete", own["id"], job=True)


def test_require_tls_serves_every_listener_over_tls():
    ui_cert = call("certificate.get_instance", call("system.general.config")["ui_certificate"])
    with config(require_tls=True, listeners=[]), running_service():
        server = parse(BUCKETS_CONF)["server"]
        assert "listen" not in server
        assert server["listen_tls"] == "0.0.0.0:9000"
        assert server["tls_cert"] == ui_cert["certificate_path"]
        assert server["tls_min_version"] == "TLSv1.2"
        assert "<HostId>" in ssh("curl -sk https://127.0.0.1:9000/")
        assert "<Code>InvalidRequest</Code>" in ssh("curl -s --max-time 3 http://127.0.0.1:9000/ || true")

        with pytest.raises(ValidationErrors) as ve:
            call("s3.update", {"listeners": [listener(tls=False)]})
        assert "require_tls" in ve.value.errors[0].errmsg, ve.value.errors

        pid = service()["pids"]
        with config(require_tls=False):
            server = parse(BUCKETS_CONF)["server"]
            assert server["listen"] == "0.0.0.0:9000"
            assert "listen_tls" not in server and "tls_min_version" not in server
            assert service()["pids"] != pid, "turning require_tls off should restart the service"


def test_tls_min_version_refuses_tls12_on_a_reload():
    probe = "openssl s_client -connect 127.0.0.1:9000 {} </dev/null >/dev/null 2>&1 && echo served || echo refused"
    with config(require_tls=True, listeners=[]), running_service():
        pid = service()["pids"]
        with config(tls_min_version="TLSv1.3"):
            assert parse(BUCKETS_CONF)["server"]["tls_min_version"] == "TLSv1.3"
            assert service()["pids"] == pid, "changing tls_min_version should not restart the service"
            assert ssh(probe.format("-tls1_2")).strip() == "refused"
            assert ssh(probe.format("-tls1_3")).strip() == "served"
        assert ssh(probe.format("-tls1_2")).strip() == "served"
