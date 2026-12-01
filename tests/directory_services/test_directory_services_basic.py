import pytest

from middlewared.test.integration.assets.api_key import api_key
from middlewared.test.integration.assets.directory_service import directoryservice
from middlewared.test.integration.assets.privilege import privilege
from middlewared.test.integration.utils import call
from middlewared.test.integration.utils.audit import expect_audit_method_calls
from middlewared.test.integration.utils.legacy_functions import SSH_TEST
from middlewared.service_exception import ValidationErrors

# As declared by plugins/network_/common.py
DEFAULT_NETWORK_DOMAIN = 'local'


@pytest.mark.parametrize('service_type', ['ACTIVEDIRECTORY', 'IPA', 'LDAP'])
def test_directory_services_ssh(service_type):
    with directoryservice(service_type) as ds:
        userobj = ds['account'].user_obj
        groupobj = call('group.get_group_obj', {'gid': userobj['pw_gid']})
        payload = {"password_login_groups": [groupobj['gr_name']]}
        try:
            with expect_audit_method_calls([{
                'method': 'ssh.update',
                'params': [payload],
                'description': 'Update SSH configuration'
            }]):
                call('ssh.update', payload)

            results = SSH_TEST('ls -la', userobj['pw_name'], ds['account'].password)
        finally:
            call('ssh.update', {"password_login_groups": []})

        assert results['result'] is True, f'{userobj}: SSH test failed: {results}'


@pytest.mark.parametrize('service_type', ['ACTIVEDIRECTORY', 'IPA', 'LDAP'])
def test_directory_services_network_domain(service_type):
    """
    While configured for directory services, confirm:
        if not LDAP
            1) Reported network domain matches the actual joined domain
            2) Cannot change the network domain
        else
            3) Network domain can be modified

        After leaving domain, confirm:
            1) Network reported domain returns to (if LDAP, remains)  default (local)
            2) Network domain can be modified.
    """

    ds_config = call('directoryservices.config')

    with directoryservice(service_type):
        ds_config = call('directoryservices.config')
        if service_type != 'LDAP':
            net_config = call('network.configuration.config')
            assert net_config['domain'] == ds_config['configuration']['domain'].lower()

            with pytest.raises(ValidationErrors, match="cannot change this parameter"):
                call('network.configuration.update', {'domain': 'block.me'})
        else:
            call('network.configuration.update', {'domain': 'ldap.dom'})

    # Test after leaving directory services
    net_config = call('network.configuration.config')
    if service_type != 'LDAP':
        assert net_config['domain'] == DEFAULT_NETWORK_DOMAIN
    else:
        assert net_config['domain'] == 'ldap.dom'

    # Final test: restore default (if necessary)
    if service_type == 'LDAP':
        call('network.configuration.update', {'domain': DEFAULT_NETWORK_DOMAIN})


@pytest.mark.parametrize('service_type', ['ACTIVEDIRECTORY', 'IPA', 'LDAP'])
def test_directory_services_api_key(service_type):
    """
    API keys may only be created for accounts that have roles granted to them by
    a privilege. Directory services cache entries carry no group membership and
    so `user.query` reports no roles for them, which means the check has to
    evaluate the group membership of the account through NSS.
    """
    with directoryservice(service_type) as ds:
        username = ds['account'].user_obj['pw_name']

        if service_type != 'LDAP':
            for priv in call('privilege.query', [['name', 'C=', ds['config']['configuration']['domain']]]):
                call('privilege.delete', priv['id'])

        with pytest.raises(Exception, match='User lacks privilege role membership'):
            with api_key(username):
                pass

        with privilege({
            'name': f'DS API key privilege ({service_type})',
            'local_groups': [],
            'ds_groups': [ds['account'].user_obj['pw_gid']],
            'roles': ['READONLY_ADMIN'],
            'web_shell': False,
        }):
            assert 'READONLY_ADMIN' in call('privilege.roles_for_user', username)

            with api_key(username):
                key_info = call('api_key.query', [['username', '=', username]], {'get': True})
                assert key_info['local'] is False
                assert key_info['revoked'] is False, key_info['revoked_reason']


@pytest.mark.parametrize('service_type', ['ACTIVEDIRECTORY', 'IPA', 'LDAP'])
def test_directory_services_set_password(service_type):
    """
    Password resets apply to local accounts only. Directory services cache entries
    carry no password hash and no password history, and so the account check has to
    reject them before `user.set_password` reads those fields.
    """
    with directoryservice(service_type) as ds:
        username = ds['account'].user_obj['pw_name']

        with pytest.raises(ValidationErrors) as ve:
            call('user.set_password', {'username': username, 'new_password': 'Canary1234!'})

        assert 'not local to the TrueNAS server' in str(ve.value), ve.value
