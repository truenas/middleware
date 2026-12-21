import pytest

from middlewared.service_exception import CallError
from middlewared.test.integration.utils import call

ZFS_PART_TYPE = "6a898cc3-1dd2-11b2-99a6-080020736631"


@pytest.fixture(scope="module")
def formatted_disk():
    name = call("disk.get_unused")[0]["name"]
    call("disk.format", name)
    try:
        yield name, call("disk.list_partitions", name)[0]
    finally:
        call("disk.wipe", name, "QUICK", job=True)


def test_get_dev_size_unknown_device():
    assert call("disk.get_dev_size", "nonexistent") is None


def test_get_dev_size_partition(formatted_disk):
    name, partition = formatted_disk
    assert call("disk.get_dev_size", partition["name"]) == partition["size"]


def test_list_partitions_unknown_disk():
    assert call("disk.list_partitions", "nonexistent") == []


def test_list_partitions_disk_without_partitions(formatted_disk):
    name = next(d["name"] for d in call("disk.get_unused") if d["name"] != formatted_disk[0])
    call("disk.wipe", name, "QUICK", job=True)
    assert call("disk.list_partitions", name) == []


def test_get_part_uuid_from_udev(formatted_disk):
    name, partition = formatted_disk
    assert call("disk.get_part_uuid_from_udev", name, ZFS_PART_TYPE) == partition["partition_uuid"]
    assert call("disk.get_part_uuid_from_udev", name, "0fc63daf-8483-4772-8e79-3d69d8477de4") is None


def test_get_part_uuid_from_udev_unknown_disk():
    with pytest.raises(CallError, match="Disk 'nonexistent' not found!"):
        call("disk.get_part_uuid_from_udev", "nonexistent", ZFS_PART_TYPE)


def test_gptid_from_part_type(formatted_disk):
    name, partition = formatted_disk
    gptid = call("disk.gptid_from_part_type", name, ZFS_PART_TYPE)
    assert gptid == f"disk/by-partuuid/{partition['partition_uuid']}"

    assert call("disk.label_to_dev", gptid) == partition["name"]
    assert call("disk.label_to_disk", gptid) == name
    assert call("disk.label_to_disk", name) == name


def test_gptid_from_part_type_not_found(formatted_disk):
    name, partition = formatted_disk
    with pytest.raises(CallError, match="not found on"):
        call("disk.gptid_from_part_type", name, "0fc63daf-8483-4772-8e79-3d69d8477de4")


def test_get_zfs_part_type():
    assert call("disk.get_zfs_part_type") == ZFS_PART_TYPE


def test_label_to_dev_missing():
    assert call("disk.label_to_dev", "nonexistent") is None
    assert call("disk.label_to_disk", "nonexistent") is None


def test_label_to_dev_not_block_device():
    assert call("disk.label_to_dev", "null") is None


def test_get_disk_from_partition(formatted_disk):
    name, partition = formatted_disk
    assert call("disk.get_disk_from_partition", partition["name"]) == name
    assert call("disk.get_disk_from_partition", name) == name
    assert call("disk.get_disk_from_partition", "nonexistent") is None


def test_get_partition_for_disk():
    assert call("disk.get_partition_for_disk", "sda", "1") == "sda1"
    assert call("disk.get_partition_for_disk", "nvme0n1", "1") == "nvme0n1p1"
    assert call("disk.get_partition_for_disk", "pmem0", "2") == "pmem0p2"


def test_list_all_partitions(formatted_disk):
    name, partition = formatted_disk
    assert partition in call("disk.list_all_partitions")
    assert call("disk.list_all_partitions", [["disk", "=", name]]) == [partition]


def test_get_partition(formatted_disk):
    name, partition = formatted_disk
    assert call("disk.get_partition", name) == partition
    assert call("disk.get_partition_with_uuids", name, [ZFS_PART_TYPE]) == partition
    assert call("disk.get_partition_with_uuids", name, ["0fc63daf-8483-4772-8e79-3d69d8477de4"]) is None


def test_get_data_partition_size(formatted_disk):
    name, partition = formatted_disk
    assert call("disk.get_data_partition_size", name) == partition["size"]
    assert call("disk.get_data_partition_size", name, 1048576) == partition["size"] - 1048576


def test_format_unknown_disk():
    with pytest.raises(CallError, match="Unable to retrieve disk details for 'nonexistent'"):
        call("disk.format", "nonexistent")


def test_format_too_small(formatted_disk):
    name, partition = formatted_disk
    with pytest.raises(CallError, match="because the disk is too small"):
        call("disk.format", name, partition["size"] * 2)


def test_format_with_size(formatted_disk):
    name, partition = formatted_disk
    call("disk.format", name, 1048577)
    try:
        assert call("disk.list_partitions", name)[0]["size"] == 1049088
    finally:
        call("disk.format", name)
