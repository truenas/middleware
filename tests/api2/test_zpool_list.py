import pytest

from middlewared.test.integration.assets.pool import another_pool
from middlewared.test.integration.utils import call, mock, pool, ssh
from middlewared.test.integration.utils.poll import poll


@pytest.fixture(scope="module")
def zpool_minimal():
    """Query the test pool with default (minimal) options."""
    results = call("zpool.list", {"pool_names": [pool]})
    assert len(results) == 1
    return results[0]


@pytest.fixture(scope="module")
def zpool_full():
    """Query the test pool with all optional sections enabled."""
    results = call(
        "zpool.list",
        {
            "pool_names": [pool],
            "properties": ["size", "capacity", "health"],
            "topology": True,
            "scan": True,
            "expand": True,
            "features": True,
        },
    )
    assert len(results) == 1
    return results[0]


class TestZpoolListMinimal:
    """Test default query returns required fields with correct types."""

    def test_name(self, zpool_minimal):
        assert zpool_minimal["name"] == pool

    def test_guid(self, zpool_minimal):
        # 64-bit guids travel as decimal strings so JSON consumers do not round them
        assert isinstance(zpool_minimal["guid"], str)
        assert int(zpool_minimal["guid"]) != 0

    def test_status(self, zpool_minimal):
        assert zpool_minimal["status"] == "ONLINE"

    def test_healthy(self, zpool_minimal):
        assert zpool_minimal["healthy"] is True

    def test_warning(self, zpool_minimal):
        assert isinstance(zpool_minimal["warning"], bool)

    def test_status_code(self, zpool_minimal):
        assert isinstance(zpool_minimal["status_code"], str)

    def test_status_detail(self, zpool_minimal):
        assert zpool_minimal["status_detail"] is None or isinstance(zpool_minimal["status_detail"], str)

    def test_optional_fields_absent(self, zpool_minimal):
        """Optional sections default to None when not requested."""
        assert zpool_minimal["properties"] is None
        assert zpool_minimal["topology"] is None
        assert zpool_minimal["scan"] is None
        assert zpool_minimal["expand"] is None
        assert zpool_minimal["features"] is None


class TestZpoolListFull:
    """Test query with all optional sections enabled."""

    def test_properties(self, zpool_full):
        props = zpool_full["properties"]
        assert isinstance(props, dict)
        for name in ("size", "capacity", "health"):
            assert name in props
            assert "raw" in props[name]
            assert "source" in props[name]
            assert "value" in props[name]

    def test_topology(self, zpool_full):
        topology = zpool_full["topology"]
        assert isinstance(topology, dict)
        for key in ("data", "log", "cache", "spares", "special", "dedup"):
            assert key in topology
            assert isinstance(topology[key], list)

    def test_topology_data_vdev(self, zpool_full):
        """At least one data vdev should exist."""
        vdevs = zpool_full["topology"]["data"]
        assert len(vdevs) > 0
        vdev = vdevs[0]
        assert "name" in vdev
        assert "vdev_type" in vdev
        assert isinstance(vdev["guid"], str)
        assert int(vdev["guid"]) != 0
        assert "state" in vdev
        assert "stats" in vdev
        assert "children" in vdev

    def test_scan(self, zpool_full):
        # scan can be None if no scrub/resilver has ever run
        scan = zpool_full["scan"]
        if scan is not None:
            assert "function" in scan
            assert "state" in scan
            assert "percentage" in scan

    def test_features(self, zpool_full):
        features = zpool_full["features"]
        assert isinstance(features, list)
        assert len(features) > 0
        feat = features[0]
        assert "name" in feat
        assert "guid" in feat
        assert "description" in feat
        assert "state" in feat


class TestZpoolListAll:
    """Test query-all mode (pool_names=None)."""

    def test_returns_all_pools(self):
        results = call("zpool.list")
        names = [p["name"] for p in results]
        assert pool in names

    def test_excludes_boot_pool(self):
        boot_pool_name = call("boot.pool_name")
        results = call("zpool.list")
        names = [p["name"] for p in results]
        assert boot_pool_name not in names


class TestZpoolListBootPool:
    """Test explicit boot pool querying."""

    def test_boot_pool_by_name(self):
        boot_pool_name = call("boot.pool_name")
        results = call("zpool.list", {"pool_names": [boot_pool_name]})
        assert len(results) == 1
        assert results[0]["name"] == boot_pool_name
        assert results[0]["status"] in ("ONLINE", "DEGRADED", "OFFLINE")

    def test_boot_pool_guid(self):
        boot_pool_name = call("boot.pool_name")
        results = call("zpool.list", {"pool_names": [boot_pool_name]})
        assert isinstance(results[0]["guid"], str)
        assert int(results[0]["guid"]) != 0


class TestZpoolListNonexistent:
    """Test querying pools that don't exist."""

    def test_nonexistent_pool_returns_empty(self):
        results = call("zpool.list", {"pool_names": ["nonexistent_pool_xyz"]})
        assert results == []


class TestZpoolListProperties:
    def test_only_unknown_property_names(self):
        results = call("zpool.list", {"pool_names": [pool], "properties": ["nonexistent_property"]})
        assert results[0]["properties"] == {}

    def test_unknown_property_names_are_skipped(self):
        results = call("zpool.list", {"pool_names": [pool], "properties": ["size", "nonexistent_property"]})
        assert list(results[0]["properties"]) == ["size"]


class TestZpoolListDefaults:
    def test_without_arguments(self):
        assert pool in [p["name"] for p in call("zpool.list")]


def test_support_vdevs_topology():
    with another_pool(
        topology=(
            4,
            lambda disks: {
                "data": [{"type": "STRIPE", "disks": disks[0:1]}],
                "cache": [{"type": "STRIPE", "disks": disks[1:2]}],
                "log": [{"type": "STRIPE", "disks": disks[2:3]}],
                "spares": disks[3:4],
            },
        )
    ) as p:
        topology = call("zpool.list", {"pool_names": [p["name"]], "topology": True})[0]["topology"]

    vdev_types = {}
    for key, vdevs in topology.items():
        vdev_types[key] = [vdev["vdev_type"] for vdev in vdevs]
    assert vdev_types == {
        "cache": ["disk"],
        "data": ["disk"],
        "dedup": [],
        "log": ["disk"],
        "spares": ["disk"],
        "special": [],
    }


def test_expand():
    with another_pool(
        topology=(
            3,
            lambda disks: {
                "data": [{"type": "RAIDZ1", "disks": disks[0:3]}],
            },
        )
    ) as p:
        name = p["name"]
        assert call("zpool.list", {"pool_names": [name], "expand": True})[0]["expand"] is None

        ssh(f"dd if=/dev/urandom of=/mnt/{name}/.expand_fill bs=1M count=512 conv=fdatasync 2>/dev/null", timeout=300)
        new_disk = call("disk.get_unused")[0]["devname"]
        ssh("echo 1048576 > /sys/module/zfs/parameters/raidz_expand_max_reflow_bytes")
        try:
            ssh(f"zpool attach -f {name} raidz1-0 /dev/{new_disk}")
            expand = poll(
                lambda: call("zpool.list", {"pool_names": [name], "expand": True})[0]["expand"],
                condition=lambda e: e["bytes_reflowed"] > 0,
                timeout=60,
                message="RAIDZ expansion did not start reflowing",
            )
        finally:
            ssh("echo 0 > /sys/module/zfs/parameters/raidz_expand_max_reflow_bytes")

        assert expand["state"] == "SCANNING"
        assert expand["expanding_vdev"] == 0
        assert expand["end_time"] is None
        assert expand["waiting_for_resilver"] == 0
        assert isinstance(expand["total_secs_left"], int)
        assert 0 < expand["percentage"] < 100

        ssh(f"zpool wait -t raidz_expand {name}", timeout=300)
        expand = call("zpool.list", {"pool_names": [name], "expand": True})[0]["expand"]

    assert expand["state"] == "FINISHED"
    assert expand["end_time"] >= expand["start_time"]
    assert expand["total_secs_left"] is None


@pytest.fixture(scope="module")
def exported_pool():
    with another_pool() as p:
        ssh(f"zpool export {p['name']}")
        try:
            yield p
        finally:
            ssh(f"zpool import -R /mnt {p['name']}")


class TestZpoolListOffline:
    def test_offline_pool(self, exported_pool):
        call("datastore.update", "storage.volume", exported_pool["id"], {"vol_all_sed": False})

        assert call("zpool.list", {"pool_names": ["test"]}) == [
            {
                "id": exported_pool["id"],
                "name": "test",
                "guid": exported_pool["guid"],
                "status": "OFFLINE",
                "healthy": False,
                "warning": False,
                "status_code": None,
                "status_detail": None,
                "properties": None,
                "topology": None,
                "scan": None,
                "expand": None,
                "features": None,
                "is_upgraded": None,
                "all_sed": False,
            }
        ]

    @pytest.mark.parametrize(
        "sed_enabled, locked_disks, status_code, status_detail",
        [
            (False, [{"name": "sdz"}], None, None),
            (True, [], None, None),
            (
                True,
                [{"name": "sdz"}],
                "LOCKED_SED_DISKS",
                "Pool might have failed to import because of 'sdz' SED disk(s) being locked",
            ),
        ],
    )
    def test_offline_all_sed_pool(self, exported_pool, sed_enabled, locked_disks, status_code, status_detail):
        call("datastore.update", "storage.volume", exported_pool["id"], {"vol_all_sed": True})

        with mock("system.sed_enabled", return_value=sed_enabled):
            with mock(
                "disk.query",
                f"""
                def mock(self, *args):
                    from types import SimpleNamespace

                    return [SimpleNamespace(**disk) for disk in {locked_disks!r}]
                """,
            ):
                entry = call("zpool.list", {"pool_names": ["test"]})[0]

        assert entry["status"] == "OFFLINE"
        assert entry["all_sed"] is True
        assert entry["status_code"] == status_code
        assert entry["status_detail"] == status_detail
