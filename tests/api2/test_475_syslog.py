import shlex
from time import sleep

import pytest
from auto_config import ha, password, user
from middlewared.test.integration.utils import call, ha_test, poll, ssh
from middlewared.test.integration.utils.client import truenas_server
from middlewared.test.integration.assets.crypto import imported_certificate
from middlewared.test.integration.assets.system import standby_syslog_to_remote_syslog

TLS_PORT = 5140
TLS_SERVER_LOG = '/tmp/syslog_tls_server.log'
# Logs what each connection sends, next to its SNI and whether it presented a client certificate
TLS_SERVER = """\
import socket
import ssl
import sys

port, cert, key, log = sys.argv[1:]
context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
context.load_cert_chain(cert, key)
context.load_verify_locations(cert)
context.verify_mode = ssl.CERT_OPTIONAL
context.sni_callback = lambda sock, name, context: setattr(sock, "sni", name)
listener = socket.create_server(("::", int(port)), family=socket.AF_INET6, dualstack_ipv6=True)
while True:
    conn = listener.accept()[0]
    try:
        with context.wrap_socket(conn, server_side=True) as sock, open(log, "a") as f:
            mutual = bool(sock.getpeercert())
            while data := sock.recv(65536):
                print(f"sni={sock.sni} mutual={mutual} {data}", file=f, flush=True)
    except OSError:
        pass
"""


# ---------------------------------------
# ---------- utility functions ----------
# ---------------------------------------


def do_syslog(ident, message, facility='syslog.LOG_USER', priority='syslog.LOG_INFO'):
    """
    This generates a syslog message on the TrueNAS server we're currently testing.
    We don't need to override IP addr or creds because we are not a syslog target.
    """
    cmd = 'python3 -c "import syslog;'
    cmd += f'syslog.openlog(ident=\\\"{ident}\\\", facility={facility});'
    cmd += f'syslog.syslog({priority},\\\"{message}\\\");syslog.closelog()"'
    ssh(cmd)


def check_syslog(log_path, message, target_user=user, target_passwd=password, remote=False, timeout=30):
    """
    Common function to check whether a particular message exists in a log file.
    This will be used to check local and remote syslog servers.

    Current implementation performs simple grep through the log file, and so
    onus is on test developer to not under-specify `message` in order to avoid
    false positives.
    """
    if remote:
        assert ha is True, "remote option is for HA only"

    target_ip = truenas_server.ip if not remote else truenas_server.ha_ips()['standby']
    sleep_time = 1
    while timeout > 0:
        found = ssh(
            f'grep -R "{message}" {log_path}',
            check=False,
            user=target_user,
            password=target_passwd,
            ip=target_ip
        )
        if not found:
            sleep(sleep_time)
            timeout -= sleep_time
        else:
            return found


def check_syslog_state(expected_state='active'):
    # Confirm syslog-ng is in requested state
    syslog_state = ssh('systemctl is-active syslog-ng').strip()
    assert syslog_state == expected_state

# -----------------------------------
# ------------ fixtures -------------
# -----------------------------------


@pytest.fixture
def erase_syslogservers():
    yield
    call('system.advanced.update', {"syslogservers": []})
    check_syslog_state()


@pytest.fixture
def tls_cert(erase_syslogservers):
    """Placeholder for adding remote certs and Restore syslog to default after testing"""
    truenas_default_id = 1
    yield truenas_default_id


@pytest.fixture(scope='module')
def trusted_cert():
    """
    Certificate that the NAS trusts, valid for every address that `tls_server` is reached at.
    It is not a CA because `tls_certificate` does not accept one.
    """
    pem = ssh(
        'openssl req -x509 -newkey rsa:2048 -nodes -days 30 -subj /CN=localhost -addext basicConstraints=CA:FALSE '
        '-addext subjectAltName=DNS:localhost,IP:127.0.0.1,IP:::1 -keyout - 2>/dev/null'
    )
    cert_start = pem.index('-----BEGIN CERTIFICATE-----')
    with imported_certificate('syslog_tls', pem[cert_start:], pem[:cert_start]) as cert:
        call('certificate.update', cert['id'], {'add_to_trusted_store': True}, job=True)
        yield cert


@pytest.fixture
def tls_server(trusted_cert):
    """TLS syslog server that runs on the NAS and logs to `TLS_SERVER_LOG`"""
    command = shlex.join([
        'python3', '-c', TLS_SERVER, str(TLS_PORT), trusted_cert['certificate_path'], trusted_cert['privatekey_path'],
        TLS_SERVER_LOG,
    ])
    pid = ssh(f'nohup {command} </dev/null >/dev/null 2>&1 & echo $!').split()[-1]
    try:
        poll(lambda: ssh(f'ss -Hltn sport = :{TLS_PORT}'), timeout=10, message='TLS syslog server is not listening')
        yield
    finally:
        ssh(f'kill {pid}; rm -f {TLS_SERVER_LOG}', check=False)


# -----------------------------------
# -------------- tests --------------
# -----------------------------------


@pytest.mark.parametrize('params', [
    {
        'ident': 'iscsi-scstd',
        'msg': 'ZZZZ: random scst test',
        'path': '/var/log/scst.log',
    },
    {
        'ident': 'iscsi-scstd',
        'msg': 'ZZZZ: random scst test',
        'path': '/var/log/scst.log',  # This is just to make sure our exclude filter works as intended
    },
    {
        'ident': 'truenas_smbhad',
        'msg': 'ZZZZ: random truenas_smbhad test',
        'path': '/var/log/truenas_smbhad.log',
    },
    {
        'ident': 'truesearchd',
        'msg': 'ZZZZ: random truesearchd test',
        'path': '/var/log/truesearchd.log',
    },
    {
        'ident': 'truesearch-indexer',
        'msg': 'ZZZZ: random truesearch-indexer test',
        'path': '/var/log/truesearchd.log',
    },
])
def test_local_syslog_filter(params):
    """
    This test validates that our syslog-ng filters are correctly placing
    messages into their respective paths in /var/log
    """
    do_syslog(
        params['ident'],
        params['msg'],
        params.get('facility', 'syslog.LOG_USER'),
        params.get('priority', 'syslog.LOG_INFO')
    )
    assert check_syslog(params['path'], params['msg'], timeout=10)
    check_syslog_state()


@pytest.mark.parametrize('log_path', [
    '/var/log/messages',
    '/var/log/syslog',
    '/var/log/daemon.log'
])
def test_filter_leak(log_path):
    """
    This test validates that our exclude filter works properly and that
    particularly spammy applications aren't polluting useful logs.
    """
    results = ssh(f'grep -R "ZZZZ:" {log_path}', complete_response=True, check=False)
    assert results['result'] is False, str(results['result'])
    check_syslog_state()


def test_set_remote_syslog(erase_syslogservers):
    """
    Basic test to validate that setting a remote syslog target
    doesn't break syslog-ng config
    """
    data = call('system.advanced.update', {'syslogservers': [{'host': '127.0.0.1'}]})
    assert data['syslogservers'][0]['host'] == '127.0.0.1'
    call('service.control', 'RESTART', 'syslogd', {'silent': False}, job=True)


def test_set_multiple_remote_syslog(erase_syslogservers):
    """
    Test to validate that setting multiple remote syslog targets
    doesn't break syslog-ng config and generates correct destinations
    """
    servers = [
        {'host': '127.0.0.1', 'transport': 'TCP', 'tls_certificate': None},
        {'host': '192.168.1.100:5514', 'transport': 'UDP', 'tls_certificate': None}
    ]
    data = call('system.advanced.update', {'syslogservers': servers})

    # Verify the servers were set correctly
    assert data['syslogservers'] == servers

    # Verify multiple destination blocks are generated in config
    conf = ssh('cat /etc/syslog-ng/syslog-ng.conf', complete_response=True)
    assert conf['result'] is True

    # Count destination blocks - should have loghost0 and loghost1
    num_remotes = conf['output'].count('destination loghost')
    assert num_remotes == 2, conf['output']


@pytest.mark.skip(reason="Test is unstable running from Jenkins")
@ha_test
def test_remote_syslog_function(erase_syslogservers):
    """
    End to end validation of remote syslog using temporary
    reconfiguration of the syslog on the standby node.
    NOTE: This passes with 'manual' testing, but fails during Jenkins runs.
          Disabling test until those issues can be resolved.
    """
    remote_ip = truenas_server.ha_ips()['standby']
    test_log = "/var/log/remote_log.txt"

    # Configure for remote syslog on the active node FIRST
    # because it also updates the standby node with the same
    payload = {"syslogservers": [{"host": remote_ip, "transport": "TCP"}]}
    data = call('system.advanced.update', payload)
    assert data['syslogservers'] == [{"host": remote_ip, "transport": "TCP", "tls_certificate": None}]
    call('service.control', 'RESTART', 'syslogd', {'silent': False}, job=True)

    # Make sure we don't have old test cruft and start with a zero byte file
    if not ssh(f'rm -f {test_log}', ip=remote_ip, check=False):
        ssh(f'rm -f {test_log}', ip=remote_ip)

    # Configure standby node as a remote syslog server
    with standby_syslog_to_remote_syslog() as remote_info:
        remote_syslog_ip, remote_log = remote_info
        assert remote_syslog_ip == remote_ip

        # Prime the remote (saves a few seconds in the wait)
        for i in range(5):
            sleep(0.1)
            ssh(f"logger '({i}) prime the remote log....'")

        # Wait for the remote log
        cntdn = 20
        while cntdn > 0:
            ssh(f"logger '({cntdn}) kick the remote log'")
            sleep(1)
            if ssh(f"ls {remote_log}", ip=remote_ip, check=False):
                val = ssh(f"wc -c < {remote_log}", ip=remote_ip)
                if int(val) > 0:
                    break
            cntdn -= 1

        # Write a real message and confirm
        do_syslog("CANARY", "In a coal mine")
        assert check_syslog(remote_log, "In a coal mine", remote=True, timeout=20)


@pytest.mark.parametrize('host,sni,mutual', [
    ('localhost', 'localhost', False),
    ('localhost', 'localhost', True),
    ('127.0.0.1', None, False),
    ('[::1]', None, False),
])
def test_remote_syslog_tls_sni(trusted_cert, tls_server, erase_syslogservers, host, sni, mutual):
    """
    Messages reach a TLS server, with SNI if it is configured by host name so that a TLS proxy
    can route by it. SNI can't carry an IP address.
    """
    call('system.advanced.update', {'syslogservers': [{
        'host': f'{host}:{TLS_PORT}',
        'transport': 'TLS',
        'tls_certificate': trusted_cert['id'] if mutual else None,
    }]})
    do_syslog('CANARY', 'In a TLS mine')

    received = check_syslog(TLS_SERVER_LOG, 'In a TLS mine')
    assert received and received.startswith(f'sni={sni} mutual={mutual} '), received


@pytest.mark.parametrize('testing', ['TLS transport', 'Mutual TLS'])
def test_remote_syslog_with_TLS(tls_cert, testing):
    """
    Confirm expected settings in syslog-ng.conf when selecting TLS transport.
    NOTE: This test does NOT confirm end-to-end functionality.
    TODO: Add remote syslog server to enable end-to-end testing:
            * Mutual TLS: Add client cert,key and CA from remote syslog server
            (For testing purposes use 'truenas_default' cert)
    The tls_cert fixture performs syslog cleanup.
    """
    remote = "127.0.0.1"
    port = "5140"
    transport = "TLS"

    test_tls = [
        f'{remote}', f'port({port})', 'transport("tls")', 'ca-file("/etc/ssl/certs/ca-certificates.crt")'
    ]
    tls_payload = {"host": f"{remote}:{port}", "transport": transport}

    if testing == "Mutual TLS":
        test_tls += [
            "key-file(\"/etc/certificates/truenas_default.key\")",
            "cert-file(\"/etc/certificates/truenas_default.crt\")"
        ]
        tls_payload["tls_certificate"] = tls_cert

    data = call('system.advanced.update', {"syslogservers": [tls_payload]})
    assert data['syslogservers'][0]['transport'] == 'TLS'

    conf = ssh(
        'grep -A10 "destination loghost" /etc/syslog-ng/syslog-ng.conf',
        complete_response=True, check=False
    )
    assert conf['result'] is True, "Missing remote entry"

    for item in test_tls:
        assert list(filter(lambda s: item in s, conf['output'].splitlines())) is not []
    check_syslog_state()
