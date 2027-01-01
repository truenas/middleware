#!/usr/bin/env python3

import os
import pytest
from contextlib import contextmanager
from middlewared.service_exception import ValidationErrors
from middlewared.test.integration.utils import call
from middlewared.test.integration.assets.pool import dataset as make_dataset


@pytest.fixture(scope='module')
def acltemplate_ds():
    """
    Setup of datasets for testing templates.
    This test shouldn't fail unless pool.dataset endpoint is
    thoroughly broken.
    """
    with make_dataset('acltemplate_posix', data={
        'acltype': 'POSIX',
        'aclmode': 'DISCARD'
    }) as posix_ds:
        with make_dataset('acltemplate_nfsv4', data={
            'acltype': 'NFSV4',
            'aclmode': 'PASSTHROUGH'
        }) as nfsv4_ds:
            yield {'POSIX': posix_ds, 'NFSV4': nfsv4_ds}


@contextmanager
def create_entry_type(acltype):
    entry = call('filesystem.acltemplate.query', [['name', '=', f'{acltype}_RESTRICTED']], {'get': True})
    acl = entry['acl']

    payload = {
        'name': f'{acltype}_TEST',
        'acl': acl,
        'acltype': entry['acltype']
    }

    template = call('filesystem.acltemplate.create', payload)

    try:
        yield template
    finally:
        call('filesystem.acltemplate.delete', template['id'])

    # Verify actually deleted
    assert call('filesystem.acltemplate.query', [['name', '=', f'{acltype}_TEST']]) == []


@pytest.fixture(scope='function')
def tmp_posix_entry():
    with create_entry_type('POSIX') as entry:
        yield entry


@pytest.fixture(scope='function')
def tmp_nfs_entry():
    with create_entry_type('NFS4') as entry:
        yield entry


@pytest.fixture(scope='function')
def tmp_acltemplates(tmp_posix_entry, tmp_nfs_entry):
    yield {'POSIX': tmp_posix_entry, 'NFSV4': tmp_nfs_entry}


def dataset_path(data, acltype):
    return os.path.join('/mnt', data[acltype])


@pytest.mark.parametrize('acltype', ['NFSV4', 'POSIX'])
def test_check_builtin_types_by_path(acltemplate_ds, acltype):
    """
    This test verifies that we can query builtins by paths, and
    that the acltype of the builtins matches that of the
    underlying path.
    """
    expected_acltype = 'POSIX1E' if acltype == 'POSIX' else 'NFS4'
    payload = {'path': dataset_path(acltemplate_ds, acltype)}
    for entry in call('filesystem.acltemplate.by_path', payload):
        assert entry['builtin'], str(entry)
        assert entry['acltype'] == expected_acltype, str(entry)

    payload['format-options'] = {'resolve_names': True, 'ensure_builtins': True}
    for entry in call('filesystem.acltemplate.by_path', payload):
        for ace in entry['acl']:
            if ace['tag'] not in ('USER_OBJ', 'GROUP_OBJ', 'USER', 'GROUP'):
                continue

            assert ace.get('who') is not None, str(ace)


@pytest.mark.parametrize('acltype', ['NFSV4', 'POSIX'])
def test_update_new_template(tmp_acltemplates, acltype):
    """
    Rename the template we created to validated that `update`
    method works.
    """
    # shallow copy is sufficient since we're not changing nested values
    payload = tmp_acltemplates[acltype].copy()

    template_id = payload.pop('id')
    payload.pop('builtin')
    orig_name = payload.pop('name')

    payload['name'] = f'{orig_name}2'

    result = call('filesystem.acltemplate.update', template_id, payload)
    assert result['name'] == payload['name']


def test_knownfail_builtin_delete(request):
    builtin_templ = call('filesystem.acltemplate.query', [['builtin', '=', True]], {'get': True})

    with pytest.raises(Exception):
        call('filesystem.acltemplate.delete', builtin_templ['id'])


def test_knownfail_builtin_update(request):
    payload = call('filesystem.acltemplate.query', [['builtin', '=', True]], {'get': True})

    tmpl_id = payload.pop('id')
    payload.pop('builtin')
    payload['name'] = 'CANARY'

    with pytest.raises(Exception):
        call('filesystem.acltemplate.update', tmpl_id, payload)


@contextmanager
def custom_template(name, acltype, acl):
    template = call('filesystem.acltemplate.create', {'name': name, 'acltype': acltype, 'acl': acl})
    try:
        yield template
    finally:
        call('filesystem.acltemplate.delete', template['id'])


def test_create_empty_acl():
    with pytest.raises(ValidationErrors) as ve:
        call('filesystem.acltemplate.create', {'name': 'EMPTY_TEST', 'acltype': 'NFS4', 'acl': []})

    assert ve.value.errors[0].attribute == 'filesystem_acltemplate_create.acl'
    assert ve.value.errors[0].errmsg == 'At least one ACL entry must be specified.'


def test_create_id_and_who():
    acl = [{
        'tag': 'USER', 'id': 0, 'who': 'root', 'type': 'ALLOW',
        'perms': {'BASIC': 'READ'}, 'flags': {'BASIC': 'INHERIT'},
    }]
    with pytest.raises(ValidationErrors) as ve:
        call('filesystem.acltemplate.create', {'name': 'ID_AND_WHO_TEST', 'acltype': 'NFS4', 'acl': acl})

    assert ve.value.errors[0].attribute == 'filesystem_acltemplate_create.acl.0.who'
    assert ve.value.errors[0].errmsg == 'id and who may not be simultaneously specified in ACL entry'


@pytest.mark.parametrize('tag,who,expected_id', [
    ('USER', 'root', 0),
    ('GROUP', 'builtin_users', 545),
])
def test_create_resolves_who(tag, who, expected_id):
    acl = [{
        'tag': tag, 'who': who, 'type': 'ALLOW',
        'perms': {'BASIC': 'READ'}, 'flags': {'BASIC': 'INHERIT'},
    }]
    with custom_template('WHO_TEST', 'NFS4', acl) as template:
        assert template['acl'][0]['id'] == expected_id
        assert template['acl'][0]['who'] is None


@pytest.mark.parametrize('tag,errmsg', [
    ('USER', 'acltemplate_nonexistent: user does not exist'),
    ('GROUP', 'acltemplate_nonexistent: group does not exist'),
])
def test_create_unknown_who(tag, errmsg):
    acl = [{
        'tag': tag, 'who': 'acltemplate_nonexistent', 'type': 'ALLOW',
        'perms': {'BASIC': 'READ'}, 'flags': {'BASIC': 'INHERIT'},
    }]
    with pytest.raises(ValidationErrors) as ve:
        call('filesystem.acltemplate.create', {'name': 'UNKNOWN_WHO_TEST', 'acltype': 'NFS4', 'acl': acl})

    assert ve.value.errors[0].attribute == 'filesystem_acltemplate_create.acl.0.who'
    assert ve.value.errors[0].errmsg == errmsg


def test_create_invalid_posix_acl():
    acl = [{'tag': 'USER_OBJ', 'id': -1, 'perms': {'READ': True, 'WRITE': True, 'EXECUTE': True}, 'default': False}]
    with pytest.raises(ValidationErrors) as ve:
        call('filesystem.acltemplate.create', {'name': 'INVALID_POSIX_TEST', 'acltype': 'POSIX1E', 'acl': acl})

    assert ve.value.errors[0].attribute == 'filesystem_acltemplate_create.acl'
    assert ve.value.errors[0].errmsg == 'access ACL must have exactly one GROUP_OBJ entry'


def test_update_name_not_unique(tmp_acltemplates):
    with pytest.raises(ValidationErrors) as ve:
        call('filesystem.acltemplate.update', tmp_acltemplates['POSIX']['id'], {'name': 'NFS4_TEST'})

    assert ve.value.errors[0].attribute == 'filesystem_acltemplate_update.name'
    assert ve.value.errors[0].errmsg == 'NFS4_TEST: name is not unique'


def test_update_empty_acl(tmp_nfs_entry):
    with pytest.raises(ValidationErrors) as ve:
        call('filesystem.acltemplate.update', tmp_nfs_entry['id'], {'acl': []})

    assert ve.value.errors[0].attribute == 'filesystem_acltemplate_update.acl'
    assert ve.value.errors[0].errmsg == 'At least one ACL entry must be specified.'


def test_by_path_acl_disabled():
    with make_dataset('acltemplate_off', data={'acltype': 'OFF', 'aclmode': 'DISCARD'}) as ds:
        assert call('filesystem.acltemplate.by_path', {'path': f'/mnt/{ds}'}) == []


def test_by_path_resolve_names_without_path():
    with pytest.raises(ValidationErrors) as ve:
        call('filesystem.acltemplate.by_path', {'format-options': {'resolve_names': True}})

    assert ve.value.errors[0].attribute == 'filesystem.acltemplate_by_path.format-options.resolve_names'
    assert ve.value.errors[0].errmsg == 'ACL entry ids may not be resolved into names unless path is provided.'


def test_by_path_ensure_builtins_nfs4(acltemplate_ds):
    acl = [{'tag': 'owner@', 'id': -1, 'type': 'ALLOW', 'perms': {'BASIC': 'FULL_CONTROL'}, 'flags': {'BASIC': 'INHERIT'}}]
    with custom_template('NFS4_ENSURE_TEST', 'NFS4', acl):
        templates = call('filesystem.acltemplate.by_path', {
            'path': '/mnt/' + acltemplate_ds['NFSV4'],
            'query-filters': [['name', '=', 'NFS4_ENSURE_TEST']],
            'format-options': {'ensure_builtins': True, 'resolve_names': True},
        })

    assert [(ace['tag'], ace['id'], ace['who'], ace['perms']) for ace in templates[0]['acl']] == [
        ('owner@', -1, 'root', {'BASIC': 'FULL_CONTROL'}),
        ('GROUP', 545, 'builtin_users', {'BASIC': 'MODIFY'}),
        ('GROUP', 544, 'builtin_administrators', {'BASIC': 'FULL_CONTROL'}),
    ]


@pytest.mark.parametrize('extra_acl,expected_masks', [
    ([], [('MASK', -1, True), ('MASK', -1, False)]),
    ([{'tag': 'MASK', 'id': -1, 'perms': {'READ': True, 'WRITE': True, 'EXECUTE': True}, 'default': False}],
     [('MASK', -1, True)]),
])
def test_by_path_ensure_builtins_posix(acltemplate_ds, extra_acl, expected_masks):
    all_perms = {'READ': True, 'WRITE': True, 'EXECUTE': True}
    acl = [
        {'tag': 'USER_OBJ', 'id': -1, 'perms': all_perms, 'default': False},
        {'tag': 'GROUP_OBJ', 'id': -1, 'perms': all_perms, 'default': False},
        {'tag': 'OTHER', 'id': -1, 'perms': all_perms, 'default': False},
    ] + extra_acl
    with custom_template('POSIX_ENSURE_TEST', 'POSIX1E', acl):
        templates = call('filesystem.acltemplate.by_path', {
            'path': '/mnt/' + acltemplate_ds['POSIX'],
            'query-filters': [['name', '=', 'POSIX_ENSURE_TEST']],
            'format-options': {'ensure_builtins': True},
        })

    added = [(ace['tag'], ace['id'], ace['default']) for ace in templates[0]['acl'][len(acl):]]
    assert added == [
        ('GROUP', 545, False),
        ('GROUP', 545, True),
        ('GROUP', 544, False),
        ('GROUP', 544, True),
    ] + expected_masks
