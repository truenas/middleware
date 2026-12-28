import re

from middlewared.test.integration.assets.pool import dataset
from middlewared.test.integration.assets.smb import smb_share
from middlewared.test.integration.utils import call, ssh


def private_datasets_directory_alerts():
    return [alert["text"] % alert["args"] for alert in call("alert.run_source", "SMBPrivateDatasetsDirectory")]


def test_private_datasets_directory_alert():
    """A directory with files in the share is reported. A dataset and an empty directory are not."""
    with dataset("cov_private_alert", {"share_type": "SMB"}) as ds:
        with smb_share(f"/mnt/{ds}", "covprivalert", {"purpose": "PRIVATE_DATASETS_SHARE"}):
            with dataset("cov_private_alert/covds"):
                files = f"/mnt/{ds}/covfiles"
                empty = f"/mnt/{ds}/covempty"
                ssh(f"mkdir {files} {empty} && touch {files}/file")

                texts = private_datasets_directory_alerts()
                assert any(f'{files} (share "covprivalert")' in text for text in texts), texts
                assert not any(f"/mnt/{ds}/covds" in text or empty in text for text in texts), texts

                ssh(f"rm -r {files} {empty}")
                assert not any(files in text for text in private_datasets_directory_alerts())


def test_private_datasets_directory_alert_cap():
    """The alert lists ten directories (MAX_DIRECTORIES_LISTED) and counts the rest."""
    with dataset("cov_private_cap", {"share_type": "SMB"}) as ds:
        with smb_share(f"/mnt/{ds}", "covprivcap", {"purpose": "PRIVATE_DATASETS_SHARE"}):
            ssh(f"for i in $(seq 12); do mkdir /mnt/{ds}/d$i && touch /mnt/{ds}/d$i/file; done")

            (text,) = private_datasets_directory_alerts()
            assert text.count('(share "') == 10, text
            assert re.search(r", and \d+ more\.", text), text
