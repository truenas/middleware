import pytest

from middlewared.api.base.validation import unchecked_object
from middlewared.api.current import DeviceDisk, DeviceDiskPartition
from middlewared.plugins.disk.sync import ident_to_dev

BY_UUID = (
    "{uuid}b9253137-a0a4-11ec-b194-3cecef615fde",
    {
        "pmem0": unchecked_object(DeviceDisk, dict(
            name="pmem0",
            serial="",
            serial_lunid=None,
            parts=[
                unchecked_object(DeviceDiskPartition, dict(
                    disk="pmem0",
                    partition_type="516e7cba-6ecf-11d6-8ff8-00022d09712b",
                    partition_uuid="b9253137-a0a4-11ec-b194-3cecef615fde",
                )),
            ],
        ))
    },
    "pmem0",
)
BY_SERIAL_LUNID = (
    "{serial_lunid}1234_XXXX",
    {
        "nvme0n1": unchecked_object(DeviceDisk, dict(name="nvme0n1", serial="", serial_lunid="1234_XXXX", parts=[])),
    },
    "nvme0n1",
)
BY_DEVICENAME = (
    "{devicename}sda",
    {
        "sda": unchecked_object(DeviceDisk, dict(name="sda", serial="", serial_lunid=None, parts=[])),
    },
    "sda",
)
BY_SERIAL = (
    "{serial}AAAAAAAA",
    {
        "sdaiy": unchecked_object(DeviceDisk, dict(name="sdaiy", serial="AAAAAAAA", serial_lunid=None, parts=[])),
    },
    "sdaiy",
)


@pytest.mark.parametrize('ident, sys_disks, result', [BY_UUID, BY_SERIAL_LUNID, BY_DEVICENAME, BY_SERIAL])
def test_ident_to_dev(ident, sys_disks, result):
    assert result == ident_to_dev(ident, sys_disks)
