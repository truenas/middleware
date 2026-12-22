import pytest

from truenas_api_client import ClientException, ValidationErrors
from middlewared.test.integration.utils import call


def test_resize_no_disks():
    with pytest.raises(ValidationErrors) as ve:
        call("disk.resize", [], job=True)

    assert ve.value.errors[0].errmsg == "At least 1 disk must be provided"


def test_resize_duplicate_disk():
    name = call("disk.get_unused")[0]["name"]
    with pytest.raises(ValidationErrors) as ve:
        call("disk.resize", [{"name": name}, {"name": name}], job=True)

    assert ve.value.errors[0].errmsg == f"Disk '{name}' specified more than once."


def test_resize_unsupported_disk_raises():
    name = call("disk.get_unused")[0]["name"]
    with pytest.raises(ClientException, match=f"Failure resizing: .*DISK: '{name}' SIZE: 1 gigabytes ERROR: "):
        call("disk.resize", [{"name": name, "size": 1}], True, True, job=True)
