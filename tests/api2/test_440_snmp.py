import contextlib
import time
import subprocess

import pytest

from middlewared.service_exception import ValidationErrors
from middlewared.test.integration.assets.account import unprivileged_user_client
from middlewared.test.integration.assets.pool import dataset, snapshot
from middlewared.test.integration.assets.filesystem import directory, mkfile
from middlewared.test.integration.utils import call, ha_test, poll, ssh
from middlewared.test.integration.utils.client import truenas_server
from middlewared.test.integration.utils.legacy_functions import async_SSH_done, async_SSH_start
from auto_config import hostname, interface, password, user, pool_name


# Alias
pp = pytest.param

COMMUNITY = 'public'
TRAPS = False
CONTACT = 'root@localhost.com'
LOCATION = 'Maryville, TN'
PASSWORD = 'testing1234'
SNMP_USER_NAME = 'snmpJoe'
SNMP_USER_AUTH = 'MD5'
SNMP_USER_PWD = "abcd1234"
SNMP_USER_PRIV = 'AES'
SNMP_USER_PHRS = "A priv pass phrase"
SNMP_USER_CONFIG = {
    "v3": True,
    "v3_username": SNMP_USER_NAME,
    "v3_authtype": SNMP_USER_AUTH,
    "v3_password": SNMP_USER_PWD,
    "v3_privproto": SNMP_USER_PRIV,
    "v3_privpassphrase": SNMP_USER_PHRS
}


EXPECTED_DEFAULT_CONFIG = {
    "location": "",
    "contact": "",
    "traps": False,
    "v3": False,
    "community": "public",
    "v3_username": "",
    "v3_authtype": "SHA",
    "v3_password": "",
    "v3_privproto": None,
    "v3_privpassphrase": None,
    "options": "",
    "zilstat": False
}

EXPECTED_DEFAULT_STATE = {
    "enable": False,
    "state": "STOPPED",
}

CMD_STATE = {
    "RUNNING": "START",
    "STOPPED": "STOP"
}


# =====================================================================
#                     Fixtures and utilities
# =====================================================================
@pytest.fixture(scope='module')
def init_and_start():
    """ Initialize and start SNMP """
    try:
        # Get initial config and start SNMP
        orig_config = call('snmp.config')
        res = call('service.control', 'START', 'snmp', job=True)
        yield (res, orig_config)
    finally:
        # Restore default config (which will also delete any created user),
        # stop SNMP and restore default enable state
        call('snmp.update', EXPECTED_DEFAULT_CONFIG)
        call('service.control', CMD_STATE[EXPECTED_DEFAULT_STATE["state"]], 'snmp', job=True)
        call('service.update', 'snmp', {"enable": EXPECTED_DEFAULT_STATE['enable']})


@pytest.fixture(scope='class')
def add_SNMPv3_user():
    call('snmp.update', SNMP_USER_CONFIG)
    assert get_systemctl_status('snmp-agent') == "RUNNING"

    res = call('snmp.get_snmp_users')
    assert SNMP_USER_NAME in res
    yield


@pytest.fixture(scope='function')
def create_nested_structure():
    """
    Create the following structure:
        tank -+-> dataset_1 -+-> dataset_2 -+-> dataset_3
              |-> zvol_1a    |-> zvol-L_2a  |-> zvol L_3a
              |-> zvol_1b    |-> zvol-L_2b  |-> zvol L_3b
              |-> file_1     |-> file_2     |-> file_3
              |-> dir_1      |-> dir_2      |-> dir_3
    TODO: Make this generic and move to assets
    """
    ds_path = ""
    ds_list = []
    zv_list = []
    dir_list = []
    file_list = []
    # Test '-' and ' ' in the name (we skip index 0)
    zvol_name = ["bogus", "zvol", "zvol-L", "zvol L"]
    with contextlib.ExitStack() as es:

        for i in range(1, 4):
            preamble = f"{ds_path + '/' if i > 1 else ''}"
            vol_path = f"{preamble}{zvol_name[i]}_{i}"

            # Create zvols
            for c in crange('a', 'b'):
                zv = es.enter_context(dataset(vol_path + c, {"type": "VOLUME", "volsize": 1048576}))
                zv_list.append(zv)

            # Create directories
            d = es.enter_context(directory(f"/mnt/{pool_name}/{preamble}dir_{i}"))
            dir_list.append(d)

            # Create files
            f = es.enter_context(mkfile(f"/mnt/{pool_name}/{preamble}file_{i}", 1048576))
            file_list.append(f)

            # Create datasets
            ds_path += f"{'/' if i > 1 else ''}dataset_{i}"
            ds = es.enter_context(dataset(ds_path))
            ds_list.append(ds)

        yield {'zv': zv_list, 'ds': ds_list, 'dir': dir_list, 'file': file_list}


def crange(c1, c2):
    """
    Generates the characters from `c1` to `c2`, inclusive.
    Simple lowercase ascii only.
    NOTE: Not safe for runtime code
    """
    ord_a = 97
    ord_z = 122
    c1_ord = ord(c1)
    c2_ord = ord(c2)
    assert c1_ord < c2_ord, f"'{c1}' must be 'less than' '{c2}'"
    assert ord_a <= c1_ord <= ord_z
    assert ord_a <= c2_ord <= ord_z
    for c in range(c1_ord, c2_ord + 1):
        yield chr(c)


def get_systemctl_status(service):
    """ Return 'RUNNING' or 'STOPPED' """
    try:
        res = ssh(f'systemctl status {service}')
    except AssertionError:
        # Return code is non-zero if service is not running
        return "STOPPED"

    action = [line for line in res.splitlines() if line.lstrip().startswith('Active')]
    return "RUNNING" if action[0].split()[2] == "(running)" else "STOPPED"


def v2c_snmpwalk(mib, hostip='localhost', community='public') -> list[str]:
    """
    Run snmpwalk with v2c protocol
    mib is the item to be gathered.  mib format examples:
        iso.3.6.1.6.3.15.1.2.2.1.3
        1.3.6.1.4.1.50536.1.2
    """
    # The call will timeout if SNMP is not running
    if hostip == 'localhost':
        res_stdout = ssh(f"snmpwalk -v2c -c'{community}' localhost {mib}")
    else:
        # Run the snmpwalk from the test runner
        res = subprocess.run(
            f"snmpwalk -v2c -c'{community}' {hostip} {mib}",
            shell=True,
            capture_output=True,
            text=True,
        )
        assert res.returncode == 0, res.stderr
        res_stdout = res.stdout

    return [x.split(':')[-1].strip(' \"') for x in res_stdout.splitlines()]


def validate_snmp_get_sysname_uses_same_ip(hostip):
    """Test that when we query a particular interface by SNMP the response comes from the same IP."""

    # Write the test in a manner that is portable between Linux and FreeBSD ... which means
    # *not* using 'any' as the interface name.  We will use the interface supplied by the
    # test runner instead.

    p = async_SSH_start(f"tcpdump -t -i {interface} -n udp port 161 -c2", user, password, hostip)
    # Give some time so that the tcpdump has started before we proceed
    time.sleep(5)

    # Get sysName.0
    v2c_snmpwalk("iso.3.6.1.2.1.1.5", hostip)

    # Now collect and process the tcpdump output
    outs, errs = async_SSH_done(p, 20)
    output = outs.strip()
    assert len(output), f"No output from tcpdump:{outs}"
    lines = output.split("\n")
    assert len(lines) == 2, f"Unexpected number of lines output by tcpdump: {outs}"
    for line in lines:
        assert line.split()[0] == 'IP'
    get_dst = lines[0].split()[3].rstrip(':')
    reply_src = lines[1].split()[1]
    assert get_dst == reply_src
    assert get_dst.endswith(".161")


def user_list_users(snmp_config) -> list[str]:
    """Run an snmpwalk as a SNMP v3 user"""

    add_cmd = None
    if snmp_config['v3_privproto']:
        authpriv_setting = 'authPriv'
        add_cmd = f"-x {snmp_config['v3_privproto']} -X \"{snmp_config['v3_privpassphrase']}\" "
    else:
        authpriv_setting = 'authNoPriv'

    cmd = f"snmpwalk -v3 -u  {snmp_config['v3_username']} -l {authpriv_setting} "
    cmd += f"-a {snmp_config['v3_authtype']} -A {snmp_config['v3_password']} "
    if add_cmd:
        cmd += add_cmd
    cmd += "localhost iso.3.6.1.6.3.15.1.2.2.1.3"

    # This call will timeout if SNMP is not running
    res = ssh(cmd)
    return [x.split(':')[-1].strip(' \"') for x in res.splitlines()]


# =====================================================================
#                           Tests
# =====================================================================
class TestSNMP:

    @pytest.fixture(scope='class')
    def restore_snmp_config(self):
        """ Restore SNMP default configuration after a parametrized test """
        try:
            # Nothing to do at the start
            yield
        finally:
            # Restore default config (which will also delete any created user)
            call('snmp.update', EXPECTED_DEFAULT_CONFIG)

    def test_configure_SNMP(self, init_and_start):
        is_running, config = init_and_start
        assert is_running

        # We should be starting with the default config
        # Check the hard way so that we can identify the culprit
        for k, v in EXPECTED_DEFAULT_CONFIG.items():
            assert config.get(k) == v, f'Expected {k}:"{v}", but found {k}:"{config.get(k)}"'

        # Make some changes that will be checked in a later test
        call('snmp.update', {
            'community': COMMUNITY,
            'traps': TRAPS,
            'contact': CONTACT,
            'location': LOCATION
        })

    def test_enable_SNMP_service_at_boot(self):
        id = call('service.update', 'snmp', {'enable': True})
        assert isinstance(id, int)

        res = call('service.query', [['service', '=', 'snmp']])
        assert res[0]['enable'] is True

    def test_SNMP_service_is_running(self):
        res = call('service.query', [['service', '=', 'snmp']])
        assert res[0]['state'] == 'RUNNING'

    def test_SNMP_settings_are_preserved(self):
        data = call('snmp.config')
        assert data['community'] == COMMUNITY
        assert data['traps'] == TRAPS
        assert data['contact'] == CONTACT
        assert data['location'] == LOCATION

    def test_SNMP_bad_community_string(self, init_and_start):
        """Confirm we reject commands using an invalid community string"""
        (started, config) = init_and_start
        assert started is True
        assert config['community'] == COMMUNITY

        with pytest.raises(Exception, match="No Response"):
            v2c_snmpwalk("iso.3.6.1.2.1.1.5", community="ValueThatDoesNotMatch")

    class TestCommunityString:
        @pytest.mark.parametrize('community_str,expect_to_pass', [
            pp('abcd1234', True, id="Valid: abcd1234"),
            pp('!$%&()+-_={}[]<>,.? abcd1234', True, id="Valid: !$%&()+-_={}[]<>,.? abcd1234"),
            pp('!$%&()+-_={}[]<>,.? abcd1234 \\', False, id="Invalid: !$%&()+-_={}[]<>,.? abcd1234 \\"),
            pp('!$%&()+-_={}[]<>,.? abcd1234 /', False, id="Invalid: !$%&()+-_={}[]<>,.? abcd1234 /"),
            pp('!$%&()+-_={}[]<>,.? abcd1234 #', False, id="Invalid: !$%&()+-_={}[]<>,.? abcd1234 #"),
            pp('!$%&()+-_={}[]<>,.? abcd1234 @', False, id="Invalid: !$%&()+-_={}[]<>,.? abcd1234 @")
        ])
        def test_SNMP_community_string(self, community_str, expect_to_pass, init_and_start, restore_snmp_config):
            """NAS-137725
            There are no documented limitations on the community string, but other major companies
            have excluded: @#/ and 'backslash'.  We will follow that."""

            (started, config) = init_and_start
            assert started is True
            assert config['community'] == COMMUNITY

            if expect_to_pass is True:
                # Confirm we can set the value
                call('snmp.update', {'community': community_str})

                # Confirm the value is in the config file
                data = call('snmp.config')
                assert data['community'] == community_str

                # Confirm we can use the value
                res = v2c_snmpwalk("iso.3.6.1.2.1.1.5", community=community_str)[0]
                # HA nodes append a node ID to the hostname.
                assert res.startswith(hostname)
            else:
                with pytest.raises(ValidationErrors, match="String should match pattern"):
                    call('snmp.update', {'community': community_str})

    def test_sysname_reply_uses_same_ip(self, init_and_start):
        validate_snmp_get_sysname_uses_same_ip(truenas_server.ip)

    @ha_test
    def test_ha_sysname_reply_uses_same_ip(self):
        validate_snmp_get_sysname_uses_same_ip(truenas_server.ip)
        validate_snmp_get_sysname_uses_same_ip(truenas_server.nodea_ip)
        validate_snmp_get_sysname_uses_same_ip(truenas_server.nodeb_ip)

    def test_SNMPv3_private_user(self, init_and_start):
        """
        The SNMP system user should always be available
        """
        # Make sure the createUser command is not present
        res = ssh("tail -2 /var/lib/snmp/snmpd.conf")
        assert 'createUser' not in res

        # Make sure the SNMP system user is a rwuser
        res = ssh("cat /etc/snmp/snmpd.conf")
        assert "rwuser snmpSystemUser" in res

        # List the SNMP users and confirm the system user
        # This also confirms the functionality of the system user
        res = call('snmp.get_snmp_users')
        assert "snmpSystemUser" in res

    @pytest.mark.parametrize('payload,attrib,errmsg', [
        ({'v3': False, 'community': ''},
            'snmp_update.community', 'This field is required when SNMPv3 is disabled'),
        ({'v3': True},
            'snmp_update.v3_username', 'This field is required when SNMPv3 is enabled'),
        ({'v3_authtype': 'AES'},
            'snmp_update.v3_authtype', 'Input should be'),
        ({'v3': True, 'v3_authtype': 'MD5'},
            'snmp_update.v3_username', 'This field is required when SNMPv3 is enabled'),
        ({'v3_password': 'short'},
            'snmp_update.v3_password', 'Password must contain at least 8 characters'),
        ({'v3_privproto': 'SHA'},
            'snmp_update.v3_privproto', 'Input should be'),
        ({'v3_privproto': 'AES'},
            'snmp_update.v3_privpassphrase', 'This field is required when SNMPv3 private protocol is specified'),
    ])
    def test_v3_validators(self, payload, attrib, errmsg, init_and_start):
        """
        All these configuration updates should fail.
        """
        with pytest.raises(ValidationErrors) as ve:
            call('snmp.update', payload)
        if attrib:
            assert f"{attrib}" in ve.value.errors[0].attribute
        if errmsg:
            assert f"{errmsg}" in ve.value.errors[0].errmsg

    @pytest.mark.usefixtures("add_SNMPv3_user")
    class TestSNMPv3User:
        def test_SNMPv3_user_function(self):
            res = user_list_users(SNMP_USER_CONFIG)
            assert SNMP_USER_NAME in res, f"Expected to find {SNMP_USER_NAME} in {res}"

        def test_SNMPv3_user_retained_across_service_restart(self):
            res = call('service.control', 'STOP', 'snmp', job=True)
            assert res is True
            res = call('service.control', 'START', 'snmp', job=True)
            assert res is True
            res = call('snmp.get_snmp_users')
            assert "snmpSystemUser" in res
            assert SNMP_USER_NAME in res

        def test_SNMPv3_user_retained_across_v3_disable(self):

            # Disable and check
            res = call('snmp.update', {'v3': False})
            assert SNMP_USER_NAME in res['v3_username']
            res = call('snmp.get_snmp_users')
            assert SNMP_USER_NAME in res

            # Enable and check
            res = call('snmp.update', {'v3': True})
            assert SNMP_USER_NAME in res['v3_username']
            res = call('snmp.get_snmp_users')
            assert SNMP_USER_NAME in res

        @pytest.mark.parametrize('key,value', [
            ('v3_username', 'ixUser'),
            ('v3_authtype', 'SHA'),
            ('v3_password', 'SimplePassword'),
            ('v3_privproto', 'DES'),
            ('v3_privpassphrase', 'Pass phrase with spaces'),
            # Restore original user name
            ('v3_username', SNMP_USER_NAME)
        ])
        def test_SNMPv3_user_changes(self, key, value):
            """
            Make changes to the SNMPv3 user name, password, etc. and confirm user function.
            This also tests a pass phrase that includes spaces.
            """
            res = call('snmp.update', {key: value})
            assert value in res[key]
            assert get_systemctl_status('snmp-agent') == "RUNNING"

            # Confirm user function after change
            user_config = call('snmp.config')
            res = user_list_users(user_config)
            assert user_config['v3_username'] in res

        def test_SNMPv3_user_delete(self):

            # Make sure the user is currently present
            res = call('snmp.get_snmp_users')
            assert SNMP_USER_NAME in res

            res = call('snmp.update', {'v3': False, 'v3_username': ''})
            # v3_authtype is defaulted to 'SHA' in the DB
            assert not any([res['v3'], res['v3_username'], res['v3_password'],
                            res['v3_privproto'], res['v3_privpassphrase']]) and 'SHA' in res['v3_authtype']
            assert get_systemctl_status('snmp-agent') == "RUNNING"

            res = call('snmp.get_snmp_users')
            assert SNMP_USER_NAME not in res

            # Make sure the user cannot perform SNMP requests
            with pytest.raises(Exception) as ve:
                res = user_list_users(SNMP_USER_CONFIG)
            assert "Unknown user name" in str(ve.value)

    def test_zvol_reporting(self, create_nested_structure, init_and_start):
        """
        The TrueNAS snmp agent should list all zvols.
        TrueNAS zvols can be created on any ZFS pool or dataset.
        The snmp agent should list them all.
        snmpwalk -v2c -cpublic localhost 1.3.6.1.4.1.50536.1.2.1.1.2
        """
        is_running, config = init_and_start
        assert is_running

        # The expectation is that the snmp agent should list the six zvols.
        created_items = create_nested_structure

        # Include a snapshot of one of the zvols
        with snapshot(created_items['zv'][0], "snmpsnap01"):
            # The agent refreshes its tables after serving a request or on its AgentX ping,
            # so the first walk after a service restart can be answered before the zvols
            # created above have been picked up.
            poll(
                lambda: v2c_snmpwalk('1.3.6.1.4.1.50536.1.2.1.1.2'),
                condition=lambda res: all(zv in res for zv in created_items['zv']),
                timeout=30,
                message=f"expected {created_items['zv']} in zvolTable",
            )

    def test_disk_temperature_reporting(self, init_and_start):
        """
        The snmp agent should list all disks with their temperatures in mC.
        The value is 0 for a disk without a sensor, as in most virtual machines.
        """
        is_running, config = init_and_start
        assert is_running

        temperatures = call('disk.temperatures')
        # The agent asks for the temperatures in a thread, so its first table can be empty.
        disks = poll(
            lambda: v2c_snmpwalk('1.3.6.1.4.1.50536.3.1.2'),
            condition=lambda res: sorted(res) == sorted(temperatures),
            timeout=30,
            message=f"expected {sorted(temperatures)} in hddTempTable",
        )
        values = [int(value) for value in v2c_snmpwalk('1.3.6.1.4.1.50536.3.1.3')]
        assert dict(zip(disks, values, strict=True)) == {
            name: pytest.approx((celsius or 0) * 1000, abs=10_000) for name, celsius in temperatures.items()
        }


def test_options_may_only_be_changed_by_a_full_admin():
    """`options` lands verbatim in snmpd.conf, so SYSTEM_GENERAL_WRITE alone may not touch it (NAS-142160)."""
    with unprivileged_user_client(['SYSTEM_GENERAL_WRITE']) as c:
        with pytest.raises(ValidationErrors) as ve:
            c.call('snmp.update', {'options': 'extend hax /bin/sh -c id'})

    assert any(error.attribute == 'snmp_update.options' for error in ve.value.errors), ve.value.errors


def test_line_breaks_are_rejected_on_every_field_rendered_into_snmpd_conf():
    """A line break would let SYSTEM_GENERAL_WRITE append the directives that `options` is marked to deny."""
    fields = {
        'location': 'rack 1\nrwcommunity hax',
        'contact': 'admin\nrwcommunity hax',
        'community': 'public\nrwcommunity hax',
        'v3_username': 'v3\nrwuser hax',
        'v3_password': 'abcdefgh"\nrwcommunity hax\n#',
        'v3_privpassphrase': 'abcdefgh"\nrwcommunity hax\n#',
    }
    with pytest.raises(ValidationErrors) as ve:
        call('snmp.update', fields)

    assert {error.attribute for error in ve.value.errors} == {f'snmp_update.{field}' for field in fields}
