import pytest

from middlewared.service_exception import ValidationErrors
from middlewared.test.integration.utils import call, ssh

from auto_config import ha, interface

NEW_HOSTNAME = 'dummy123'


def fetch_hostname():
    name = ssh('hostname').strip()
    if ha:
        return name.removesuffix('-nodea').removesuffix('-nodeb')
    return name


def config_read_hostname():
    config = call('network.configuration.config')
    if ha:
        return config['hostname_virtual']
    else:
        return config['hostname']


def config_set_hostname(name):
    if ha:
        payload = {'hostname': f'{name}-nodea',
                   'hostname_b': f'{name}-nodeb',
                   'hostname_virtual': name}
    else:
        payload = {'hostname': name}
    call('network.configuration.update', payload)


def test_changing_hostname():
    current_hostname = config_read_hostname()

    config_set_hostname(NEW_HOSTNAME)
    try:
        assert fetch_hostname() == NEW_HOSTNAME
    finally:
        config_set_hostname(current_hostname)
        assert fetch_hostname() == current_hostname


@pytest.fixture
def restore_ipv6gateway():
    config = call('network.configuration.config')
    try:
        yield
    finally:
        call('network.configuration.update', {'ipv6gateway': config['ipv6gateway'], 'domains': config['domains']})


def test_scoped_link_local_ipv6_gateway(restore_ipv6gateway):
    gateway = f'fe80::1%{interface}'
    call('network.configuration.update', {'ipv6gateway': gateway})
    config = call('network.configuration.config')
    assert config['ipv6gateway'] == gateway
    assert config['state']['ipv6gateway'] == gateway
    assert f'via fe80::1 dev {interface}' in ssh('ip -6 route show default')

    # The UI sends the stored gateway along with every other field on each save
    call('network.configuration.update', {'domains': ['ipv6gw.test'], 'ipv6gateway': gateway})
    assert call('network.configuration.config')['domains'] == ['ipv6gw.test']


def test_scoped_link_local_ipv6_gateway_missing_interface(restore_ipv6gateway):
    with pytest.raises(ValidationErrors) as ve:
        call('network.configuration.update', {'ipv6gateway': 'fe80::1%nonexistent0'})

    assert ve.value.errors[0].attribute == 'global_configuration_update.ipv6gateway'


def test_unscoped_link_local_ipv6_gateway(restore_ipv6gateway):
    with pytest.raises(ValidationErrors) as ve:
        call('network.configuration.update', {'ipv6gateway': 'fe80::1'})

    assert ve.value.errors[0].attribute == 'global_configuration_update.ipv6gateway'
    assert 'must include its interface' in ve.value.errors[0].errmsg


def test_stored_unscoped_link_local_ipv6_gateway(restore_ipv6gateway):
    config_id = call('network.configuration.config')['id']
    call('datastore.update', 'network.globalconfiguration', config_id, {'gc_ipv6gateway': 'fe80::1'})

    call('network.configuration.update', {'domains': ['ipv6gw.test'], 'ipv6gateway': 'fe80::1'})
    assert call('network.configuration.config')['domains'] == ['ipv6gw.test']
