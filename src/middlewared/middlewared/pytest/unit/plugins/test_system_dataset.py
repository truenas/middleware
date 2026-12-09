import pytest

from middlewared.plugins.system_dataset.hierarchy import get_system_dataset_spec

ENTRY_KEYS = {'name', 'props', 'chown_config', 'mountpoint', 'create_paths', 'post_mount_actions', 'pwenc_encrypted'}


def check_entry(entry):
    assert entry.keys() <= ENTRY_KEYS
    assert isinstance(entry['name'], str)
    assert isinstance(entry.get('mountpoint', ''), str)
    assert isinstance(entry.get('pwenc_encrypted', False), bool)

    props = entry['props']
    assert props['mountpoint'] == 'legacy'
    assert props['readonly'] == 'off'
    assert props['snapdir'] == 'hidden'
    assert isinstance(props.get('canmount', ''), str)

    for key in ('uid', 'gid', 'mode'):
        assert isinstance(entry['chown_config'][key], int)

    for path in entry.get('create_paths', []):
        assert isinstance(path['path'], str)
        assert isinstance(path['uid'], int)
        assert isinstance(path['gid'], int)
        assert isinstance(path.get('mode', 0), int)

    for action in entry.get('post_mount_actions', []):
        assert isinstance(action['method'], str)
        for arg in action.get('args', []):
            assert isinstance(arg, str)


@pytest.mark.parametrize('pool_name,uuid', [
    ('test', '12345678'),
    ('test2', '12345679'),
])
def test_system_dataset_spec(pool_name, uuid):
    for entry in get_system_dataset_spec(pool_name, uuid):
        check_entry(entry)
