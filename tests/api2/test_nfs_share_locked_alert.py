import contextlib

from middlewared.service_exception import InstanceNotFound
from middlewared.test.integration.assets.pool import another_pool, dataset
from middlewared.test.integration.utils import call
from middlewared.test.integration.utils.alert import (
    wait_for_share_locked_alert,
    wait_for_share_locked_alert_cleared,
)


PASSPHRASE = '12345678'


def encryption_props():
    return {
        'encryption_options': {'generate_key': False, 'passphrase': PASSPHRASE},
        'encryption': True,
        'inherit_encryption': False,
    }


@contextlib.contextmanager
def nfs_share(path):
    share_id = call('sharing.nfs.create', {'path': path})['id']
    try:
        yield share_id
    finally:
        with contextlib.suppress(InstanceNotFound):
            call('sharing.nfs.delete', share_id)


@contextlib.contextmanager
def nfs_service():
    call('service.control', 'START', 'nfs', job=True)
    try:
        yield
    finally:
        call('service.control', 'STOP', 'nfs', job=True)


def test_share_locked_alert_on_dataset_lock_unlock():
    """Creating an NFS share on a locked dataset generates a ShareLocked alert.
    Unlocking the dataset clears the alert."""
    with dataset('encrypted_nfs', encryption_props()) as ds:
        with nfs_share(f'/mnt/{ds}') as share_id:
            with nfs_service():
                # Verify share is not locked initially
                share = call('sharing.nfs.get_instance', share_id)
                assert share['locked'] is False

                # Lock the dataset
                call('pool.dataset.lock', ds, job=True)

                # Share should now report as locked
                share = call('sharing.nfs.get_instance', share_id)
                assert share['locked'] is True

                # Locking the dataset should generate a ShareLocked alert
                alert = wait_for_share_locked_alert('NFS', share_id)
                assert alert is not None, 'ShareLocked alert was not created after locking dataset'
                assert alert['level'] == 'WARNING'

                # Unlock the dataset — the attachment delegate should clear the alert
                call('pool.dataset.unlock', ds, {
                    'datasets': [{'name': ds, 'passphrase': PASSPHRASE}],
                    'recursive': True,
                }, job=True)

                # Verify the share is unlocked
                share = call('sharing.nfs.get_instance', share_id)
                assert share['locked'] is False

                assert wait_for_share_locked_alert_cleared('NFS', share_id), \
                    'ShareLocked alert was not cleared after unlocking dataset'


def test_stale_locked_alert_cleared_on_exports_regeneration():
    """The unlock at boot uses `toggle_attachments=False`, so the attachment delegate does not clear the alert."""
    assert call('service.query', [['service', '=', 'nfs']], {'get': True})['state'] == 'STOPPED'

    with dataset('encrypted_nfs_boot', encryption_props()) as ds:
        with nfs_share(f'/mnt/{ds}') as share_id:
            call('pool.dataset.lock', ds, job=True)
            # The lock does not regenerate the exports when NFS is stopped.
            call('etc.generate', 'nfsd')
            assert wait_for_share_locked_alert('NFS', share_id) is not None

            call('pool.dataset.unlock', ds, {
                'datasets': [{'name': ds, 'passphrase': PASSPHRASE}],
                'recursive': True,
                'toggle_attachments': False,
            }, job=True)
            assert call('sharing.nfs.get_instance', share_id)['locked'] is False
            assert wait_for_share_locked_alert('NFS', share_id) is not None

            call('etc.generate', 'nfsd')
            assert wait_for_share_locked_alert_cleared('NFS', share_id)


def test_share_stays_editable_after_pool_destroy():
    with another_pool() as p:
        call('pool.dataset.create', {'name': f'{p["name"]}/leftover'})
        with nfs_share(f'/mnt/{p["name"]}/leftover') as share_id:
            call('pool.export', p['id'], {'destroy': True, 'cascade': False}, job=True)

            assert call('sharing.nfs.get_instance', share_id)['enabled'] is False
            assert call('sharing.nfs.update', share_id, {'comment': 'leftover'})['comment'] == 'leftover'
