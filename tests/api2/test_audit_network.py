import pytest

from auto_config import ha
from middlewared.test.integration.assets.interface import configured_interface, dummy_interfaces
from middlewared.test.integration.utils import call, disable_failover
from middlewared.test.integration.utils.audit import expect_audit_method_calls


@pytest.fixture(scope='function')
def network_interface_prep():
    """Create dummy interface and clean up when done"""
    with dummy_interfaces("dummy99"):
        with configured_interface("dummy99", {
            'ipv4_dhcp': False,
            'ipv6_auto': False,
            'description': 'Test dummy interface',
        }):
            yield ("dummy99", "vlan999")


def test_network_globalconfig_audit():
    """
    Test the auditing of network global configuration changes
    """
    initial_network_config = call('network.configuration.config')
    try:
        # UPDATE
        temp_hostname = '-'.join([initial_network_config['hostname'], 'temporary'])
        payload = {
            'hostname': temp_hostname
        }
        with expect_audit_method_calls([{
            'method': 'network.configuration.update',
            'params': [payload],
            'description': 'Update network global configuration',
        }]):
            call('network.configuration.update', payload)
    finally:
        # Restore initial state
        restore_payload = {
            'hostname': initial_network_config['hostname'],
        }
        call('network.configuration.update', restore_payload)


def test_network_interface_audit(network_interface_prep):
    """
    Test the auditing of interface create, update, delete, commit and rollback operations
    """
    dummy_if, vlan_name = network_interface_prep
    vlan_tag = 100
    test_ip = "192.168.99.1"
    test_standby_ip = "192.168.99.2"
    test_virtual_ip = "192.168.99.3"
    test_netmask = 24

    # CREATE VLAN
    create_payload = {
        'type': 'VLAN',
        'name': vlan_name,
        'vlan_parent_interface': dummy_if,
        'vlan_tag': vlan_tag,
        'ipv4_dhcp': False,
        'ipv6_auto': False,
    }
    with disable_failover():
        with expect_audit_method_calls([{
            'method': 'interface.create',
            'params': [create_payload],
            'description': f'Network interface create {vlan_name}',
        }]):
            result = call('interface.create', create_payload)
            assert result['name'] == vlan_name
            assert result['type'] == 'VLAN'

    # Commit the changes and confirm the audit entry
    with disable_failover():
        with expect_audit_method_calls([{
            'method': 'interface.commit',
            'params': [{'rollback': False}],
            'description': 'Network interface commit pending changes',
        }]):
            call('interface.commit', {'rollback': False})

    # Verify the VLAN was created
    ds_list = call('datastore.query', 'network.interfaces', [], {"select": ["int_interface"]})
    query_list = call('interface.query', [], {"select": ["name"]})
    assert any(d.get('int_interface') == 'dummy99' for d in ds_list)
    assert any(d.get('name') == 'dummy99' for d in query_list)

    vlan_iface = call('interface.get_instance', vlan_name)
    assert vlan_iface is not None, f"VLAN {vlan_name} was not created"

    # UPDATE VLAN with static IP
    update_payload = {
        'aliases': [{
            'type': 'INET',
            'address': test_ip,
            'netmask': test_netmask,
        }]
    }
    if ha:
        update_payload['failover_aliases'] = [{'type': 'INET', 'address': test_standby_ip}]
        update_payload['failover_virtual_aliases'] = [{'type': 'INET', 'address': test_virtual_ip}]
    with disable_failover():
        with expect_audit_method_calls([{
            'method': 'interface.update',
            'params': [vlan_iface['id'], update_payload],
            'description': f'Network interface update {vlan_name}',
        }]):
            call('interface.update', vlan_iface['id'], update_payload)

    # Rollback the update and confirm the audit entry
    with expect_audit_method_calls([{
        'method': 'interface.rollback',
        'params': [],
        'description': 'Network interface rollback pending changes',
    }]):
        # Rollback does not check for disabled failover
        call('interface.rollback')

    # DELETE VLAN
    with disable_failover():
        with expect_audit_method_calls([{
            'method': 'interface.delete',
            'params': [vlan_name],
            'description': f'Network interface delete {vlan_name}',
        }]):
            call('interface.delete', vlan_name)
        call('interface.commit', {'rollback': False})
    assert call('interface.query', [['name', '=', vlan_name]]) == []
