import pytest

from middlewared.service_exception import ValidationErrors
from middlewared.test.integration.assets.account import user
from middlewared.test.integration.assets.pool import dataset
from middlewared.test.integration.assets.smb import smb_share
from middlewared.test.integration.utils import call


def _home_user(home, **overrides):
    """Base payload for a non-SMB local user with an explicit home path."""
    payload = {
        "username": "covhu",
        "full_name": "cov home user",
        "group_create": True,
        "smb": False,
        "password": "test1234",
        "home": home,
    }
    payload.update(overrides)
    return payload


def test_home_create_in_private_datasets_share():
    with dataset("cov_private_home", {"share_type": "SMB"}) as ds:
        with smb_share(f"/mnt/{ds}", "covprivate", {"purpose": "PRIVATE_DATASETS_SHARE"}):
            with dataset("cov_private_home/covuser") as child:
                for parent in (f"/mnt/{ds}", f"/mnt/{child}"):
                    with pytest.raises(ValidationErrors) as ve:
                        call("user.create", _home_user(parent, home_create=True))

                    assert 'in the private datasets SMB share "covprivate"' in str(ve.value), ve.value


def test_home_at_private_datasets_share_path():
    """The share path cannot be a home, even without home_create. A dataset in the share can."""
    with dataset("cov_private_root", {"share_type": "SMB"}) as ds:
        with smb_share(f"/mnt/{ds}", "covprivroot", {"purpose": "PRIVATE_DATASETS_SHARE"}):
            with pytest.raises(ValidationErrors) as ve:
                call("user.create", _home_user(f"/mnt/{ds}", home_create=False))

            assert 'SMB share "covprivroot" cannot be a home directory' in str(ve.value), ve.value

            with dataset("cov_private_root/covuser") as child:
                with user(_home_user(f"/mnt/{child}", username="covuser", home_create=False)):
                    pass


def test_unchanged_home_at_private_datasets_share_path():
    """A user whose home is already the share path can still be edited, also if the home is sent again."""
    with dataset("cov_private_old", {"share_type": "SMB"}) as ds:
        home = f"/mnt/{ds}"
        with user(_home_user(home, home_create=False)) as u:
            with smb_share(home, "covprivold", {"purpose": "PRIVATE_DATASETS_SHARE"}):
                call("user.update", u["id"], {"home": home, "full_name": "changed"})
                assert call("user.get_instance", u["id"])["full_name"] == "changed"
