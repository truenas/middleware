import os
import time

import pytest

from auto_config import domain, gateway, ha, ha_license, hostname, interface, netmask, pool_name
from middlewared.test.integration.assets.rdma_peer_vm import guest_image
from middlewared.test.integration.utils import call, fail, pool, settle_ha, truenas_server


def setup_ssh():
    root_id = call('user.query', [['username', '=', 'root']], {'get': True})['id']
    call('user.update', root_id, {'ssh_password_enabled': True})
    call('service.control', 'START', 'ssh', job=True)
    call('service.update', 'ssh', {'enable': True})
    call('ssh.update', {'passwordauth': True})


def apply_and_verify_license():
    if ha_license:
        _license_string = ha_license
    else:
        with open(os.environ.get('license_file', '/root/license.txt')) as f:
            _license_string = f.read()

    # apply license
    call('truenas.license.upload', _license_string)

    # verify license is applied
    assert call('failover.licensed') is True

    retries = 30
    sleep_time = 1
    for i in range(retries):
        if call('failover.call_remote', 'failover.licensed') is False:
            # we call a hook that runs in a background task
            # so give it a bit to propagate to other controller
            # furthermore, our VMs are...well...inconsistent to say the least
            # so sometimes this is almost instant while others I've 10+ secs
            time.sleep(sleep_time)
        else:
            break
    else:
        assert False, 'Timed out after waiting on license to sync to standby'


def set_netinfo():
    info = {
        'domain': domain,
        'ipv4gateway': gateway,
        'hostname': os.environ['hostname'],
        'hostname_b': os.environ['hostname_b'],
        'hostname_virtual': os.environ['hostname_virtual'],
        'nameserver1': os.environ['primary_dns'],
        'nameserver2': os.environ.get('secondary_dns', ''),
    }

    call('network.configuration.update', info)
    call('smb.update', {'netbiosname': info['hostname_virtual']})


def set_netinfo_single():
    call('smb.update', {'netbiosname': hostname})
    call('network.configuration.update', {'hostname': hostname})


def set_interfaces():
    payload = {
        'ipv4_dhcp': False,
        'ipv6_auto': False,
        'failover_critical': True,
        'failover_group': 1,
        'aliases': [
            {
                'type': 'INET',
                'address': os.environ['controller1_ip'],
                'netmask': int(netmask)
            }
        ],
        'failover_aliases': [
            {
                'type': 'INET',
                'address': os.environ['controller2_ip'],
            }
        ],
        'failover_virtual_aliases': [
            {
                'type': 'INET',
                'address': os.environ['virtual_ip'],
            }
        ],
    }
    # CI VMs can stall for seconds, which would trigger failover with the default timeout
    call('failover.update', {'disabled': True, 'master': True, 'timeout': 10})
    call('interface.update', interface, payload)
    call('interface.commit')
    call('interface.checkin')

    truenas_server.ip = os.environ['virtual_ip']
    truenas_server.nodea_ip = os.environ['controller1_ip']
    truenas_server.nodeb_ip = os.environ['controller2_ip']
    truenas_server.server_type = os.environ['SERVER_TYPE']

    deadline = time.monotonic() + 60
    while True:
        try:
            last = [i['address'] for i in call('interface.ip_in_use', {'ipv4': True})]
            if truenas_server.ip in last:
                break
        except Exception as exc:
            last = repr(exc)
        if time.monotonic() > deadline:
            raise TimeoutError(f"VIP {truenas_server.ip} not up after 60s: {last}")
        time.sleep(2)

    # Make extra sure the configuration is synced to VM and we reboot
    try:
        call('failover.sync_to_peer', {'reboot': True})
    except Exception:
        pass


def set_static_interface():
    # For non-HA we want a static IP

    # First let's copy in any DHCP provided default route, and DNS
    payload = {}
    conf = call('network.configuration.config')
    for key, val in conf.get('state', {}).items():
        if val and key in conf:
            payload[key] = val
    call('network.configuration.update', payload)

    # Next update the interface to turn off DHCP
    payload = {
        'ipv4_dhcp': False,
        'ipv6_auto': False,
        'aliases': [
            {
                'type': 'INET',
                'address': os.environ['MIDDLEWARE_TEST_IP'],
                'netmask': int(netmask)
            }
        ],
    }
    call('interface.update', interface, payload)
    call('interface.commit')
    call('interface.checkin')
    time.sleep(3)


def create_permanent_pool():
    # Create a pool if one doesn't already exist
    if [] == call('pool.query', [["name", "=", pool]]):
        unused_disks = call('disk.get_unused')
        assert len(unused_disks) > 0
        call('pool.create', {
            'name': pool,
            'topology': {
                'data': [{
                    'type': 'STRIPE', 'disks': [unused_disks[0]['name']]
                }]
            }
        }, job=True)

    if ha:
        call('failover.update', {'disabled': False, 'master': True})


def setup_server_ha():
    stage = None
    try:
        stage = 'SETUP_SSH'
        setup_ssh()
        stage = 'APPLY_LICENSE'
        apply_and_verify_license()
        stage = 'SETUP_NETINFO'
        set_netinfo()
        stage = 'SETUP_INTERFACES'
        set_interfaces()
        stage = 'SETUP_POOL'
        create_permanent_pool()
        settle_ha()
    except Exception as exc:
        fail(f'{stage}: failed to set up truenas server: {exc}')


def setup_server_single():
    stage = None
    try:
        stage = 'SETUP_SSH'
        setup_ssh()
        stage = 'SETUP_NETINFO'
        set_netinfo_single()
        stage = 'SETUP_INTERFACE'
        set_static_interface()
        stage = 'SETUP_POOL'
        create_permanent_pool()
    except Exception as exc:
        fail(f'{stage}: failed to set up truenas server: {exc}')


def pytest_sessionstart(session):
    setup_fn = setup_server_ha if ha else setup_server_single
    setup_fn()


@pytest.fixture(scope="module")
def rdma_peer_image():
    """The guest image for RDMA peer VMs (``assets/rdma_peer_vm.py``), built for each module that uses it.

    Every user goes through this fixture, so the image could be shared by a whole session by changing
    the scope, at the cost of keeping it on the test pool (several GB) until the session ends.
    """
    with guest_image(pool_name) as image:
        yield image
