import contextlib
import time

import pytest

from truenas_api_client import ClientException, ValidationErrors
from middlewared.test.integration.assets.pool import another_pool
from middlewared.test.integration.utils import call, mock, ssh
from middlewared.test.integration.utils.alert import wait_for_alerts_by_class
from middlewared.test.integration.utils.poll import poll


# ---------------------------------------------------------------------------
# Topology helpers
# ---------------------------------------------------------------------------

_2_disk_mirror_topology = (2, lambda disks: {
    "data": [{"type": "MIRROR", "disks": disks[0:2]}],
})

_3_disk_raidz1_topology = (3, lambda disks: {
    "data": [{"type": "RAIDZ1", "disks": disks[0:3]}],
})

_3_disk_draid1_topology = (3, lambda disks: {
    "data": [{
        "type": "DRAID1",
        "disks": disks[0:3],
        "draid_data_disks": 1,
        "draid_spare_disks": 0,
    }],
})

_3_disk_mirror_with_spare_topology = (3, lambda disks: {
    "data": [{"type": "MIRROR", "disks": disks[0:2]}],
    "spares": disks[2:3],
})

_TOPOLOGY_FILL_MIB = 512
_ACTION_FILL_MIB = 8192


@contextlib.contextmanager
def suspended_scan_progress():
    path = "/sys/module/zfs/parameters/zfs_scan_suspend_progress"
    ssh(f"echo 1 > {path}")
    try:
        yield
    finally:
        ssh(f"echo 0 > {path}")


def _fill_pool(pool_name, size_mib=_ACTION_FILL_MIB):
    """Write random data to the pool so scrubs take long enough to pause/cancel."""
    ssh(f'dd if=/dev/urandom of=/mnt/{pool_name}/.scrub_fill '
        f'bs=1M count={size_mib} conv=fdatasync 2>/dev/null',
        timeout=300)


def _get_scan(pool_name):
    """Return the scan dict for a pool."""
    return call("zpool.query", {
        "pool_names": [pool_name], "scan": True,
    })[0]["scan"]


def _start_scrub_bg(pool_name: str) -> dict:
    """Start a scrub in the background and wait until it is running.

    The zpool.scrub.run job blocks until the scrub finishes, so calling
    without job=True returns the job ID immediately while the scrub runs
    in the background.
    """
    call("zpool.scrub.run", {"pool_name": pool_name, "action": "START", "threshold": 0})
    for _ in range(30):
        scan = _get_scan(pool_name)
        if scan and scan["state"] == "SCANNING":
            return scan
        time.sleep(0.1)
    pytest.fail("Scrub did not start")


def _cancel_scrub(pool_name):
    """Best-effort cancel of any running scrub on the pool."""
    try:
        call("zpool.scrub.run", {
            "pool_name": pool_name,
            "action": "CANCEL",
        }, job=True)
    except ClientException:
        pass


# ---------------------------------------------------------------------------
# Test: nonexistent pool
# ---------------------------------------------------------------------------

def test_nonexistent_pool():
    """CANCEL on a nonexistent pool should raise an error.

    START is not tested here because run_impl silently swallows errors
    for START and creates a ScrubNotStarted alert instead of raising.
    """
    with pytest.raises(ClientException):
        call("zpool.scrub.run", {
            "pool_name": "nonexistent_pool_xyz",
            "action": "CANCEL",
        }, job=True)


def test_threshold_too_large():
    with pytest.raises(ValidationErrors) as ve:
        call("zpool.scrub.run", {"pool_name": "nonexistent_pool_xyz", "threshold": 10001}, job=True)

    assert [(e.attribute, e.errmsg) for e in ve.value.errors] == [
        ("data.threshold", "Input should be less than or equal to 10000"),
    ]


# ---------------------------------------------------------------------------
# Parametrized topology tests — verify scrub works on each vdev layout.
# Only start + error-scrub need topology coverage; action semantics
# (pause, cancel) are topology-independent.
# ---------------------------------------------------------------------------

@pytest.fixture(
    scope="class",
    params=[
        _2_disk_mirror_topology,
        _3_disk_raidz1_topology,
        _3_disk_draid1_topology,
        _3_disk_mirror_with_spare_topology,
    ],
    ids=["mirror", "raidz1", "draid1", "mirror+spare"],
)
def scrub_pool(request):
    """Create one pool per topology, fill it, and share across all tests."""
    with another_pool(topology=request.param) as p:
        _fill_pool(p["name"], _TOPOLOGY_FILL_MIB)
        yield p


class TestZpoolScrubTopology:
    """Verify scrub and error-scrub complete on each pool topology."""

    def test_start(self, scrub_pool):
        call("zpool.scrub.run", {
            "pool_name": scrub_pool["name"],
            "action": "START",
            "threshold": 0,
        }, job=True)

        scan = _get_scan(scrub_pool["name"])
        assert scan["function"] == "SCRUB"
        assert scan["state"] == "FINISHED"

    def test_error_scrub(self, scrub_pool):
        """ERRORSCRUB completes without error (no blocks with known errors)."""
        call("zpool.scrub.run", {
            "pool_name": scrub_pool["name"],
            "scan_type": "ERRORSCRUB",
            "action": "START",
            "threshold": 0,
        }, job=True)


# ---------------------------------------------------------------------------
# Single shared pool for all remaining tests (action semantics, threshold,
# validation-bypass, alerts, conflicts).
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def shared_pool():
    """One mirror pool shared by all non-topology tests."""
    with another_pool(topology=_2_disk_mirror_topology) as p:
        _fill_pool(p["name"])
        yield p


class TestZpoolScrubActions:
    """Verify pause, resume, cancel, and conflict semantics.

    Tests that need a running scrub use ``_start_scrub_bg`` which calls
    without job=True (returns immediately) and polls until the scrub is
    confirmed SCANNING.
    """

    @pytest.fixture(autouse=True)
    def _cancel_active_scrub(self, shared_pool):
        yield
        _cancel_scrub(shared_pool["name"])

    def test_pause_and_resume(self, shared_pool):
        name = shared_pool["name"]
        start_time = _start_scrub_bg(name)["start_time"]

        call("zpool.scrub.run", {"pool_name": name, "action": "PAUSE"}, job=True)

        scan = _get_scan(name)
        assert scan["state"] == "SCANNING"
        assert scan["pause"] is not None

        # The ScrubPaused source reports nothing while the pause is younger
        # than the alert threshold.
        assert call("alert.run_source", "ScrubPaused") == []

        # A zero threshold makes the pause old enough to alert.
        with mock("pool.scrub.alert_threshold", return_value=0):
            alerts = call("alert.run_source", "ScrubPaused")

        assert [a["args"] for a in alerts if a["klass"] == "ScrubPaused"] == [name], alerts

        # Resume — the job blocks until the resumed scrub finishes.
        call("zpool.scrub.run", {"pool_name": name, "action": "START", "threshold": 0}, job=True)

        scan = _get_scan(name)
        assert scan["function"] == "SCRUB"
        assert scan["state"] == "FINISHED"
        # start_time unchanged proves this was a resume, not a restart
        assert scan["start_time"] == start_time

    def test_cancel(self, shared_pool):
        name = shared_pool["name"]
        _start_scrub_bg(name)
        call("zpool.scrub.run", {"pool_name": name, "action": "CANCEL"}, job=True)

        scan = _get_scan(name)
        assert scan["state"] == "CANCELED"

    def test_duplicate_scrub_start(self, shared_pool):
        """Starting a scrub while one is already running is silently ignored.

        The original pool.scrub.run checked scan state and returned False when
        a scrub was already running.  run_impl preserves this by treating
        ZpoolScrubAlreadyRunningException as silently ignored.
        """
        name = shared_pool["name"]

        start_time = _start_scrub_bg(name)["start_time"]
        call("zpool.scrub.run", {"pool_name": name, "action": "START", "threshold": 0}, job=True)

        scan = _get_scan(name)
        assert scan["start_time"] == start_time, "A second scrub should not have started"

    def test_errorscrub_while_scrub_paused(self, shared_pool):
        """Starting an ERRORSCRUB while a regular scrub is paused creates a ScrubNotStarted alert."""
        name = shared_pool["name"]

        _start_scrub_bg(name)
        call("zpool.scrub.run", {"pool_name": name, "action": "PAUSE"}, job=True)
        call("zpool.scrub.run", {
            "pool_name": name,
            "scan_type": "ERRORSCRUB",
            "action": "START",
            "threshold": 0,
        }, job=True)

        alerts = wait_for_alerts_by_class("ScrubNotStarted")
        assert name in [a["args"]["pool"] for a in alerts], alerts

    def test_pause_paused_scrub(self, shared_pool):
        name = shared_pool["name"]

        _start_scrub_bg(name)
        call("zpool.scrub.run", {"pool_name": name, "action": "PAUSE"}, job=True)

        with pytest.raises(ClientException, match="'test': scrub is paused"):
            call("zpool.scrub.run", {"pool_name": name, "action": "PAUSE"}, job=True)


class TestStartValidation:
    """START silently skips the scrub or creates a ScrubNotStarted alert when validation fails."""

    def test_not_master_node(self, shared_pool):
        name = shared_pool["name"]
        scan = _get_scan(name)

        with mock("failover.is_single_master_node", return_value=False):
            call("zpool.scrub.run", {"pool_name": name, "action": "START", "threshold": 0}, job=True)

        assert _get_scan(name) == scan

    def test_pool_not_in_database(self):
        call("zpool.scrub.run", {"pool_name": "nonexistent_pool_xyz", "action": "START", "threshold": 0}, job=True)

        try:
            alerts = poll(
                lambda: [
                    a["args"] for a in call("alert.list")
                    if a["klass"] == "ScrubNotStarted" and a["args"]["pool"] == "nonexistent_pool_xyz"
                ],
                timeout=30,
                message="ScrubNotStarted alert was not created",
            )
            assert alerts == [{"pool": "nonexistent_pool_xyz", "text": "'nonexistent_pool_xyz' not found"}]
        finally:
            call("alert.oneshot_delete", "ScrubNotStarted", "nonexistent_pool_xyz")

    def test_recently_created_pool_not_due(self):
        with another_pool({"name": "test_not_due"}) as p:
            call("zpool.scrub.run", {"pool_name": p["name"], "action": "START", "threshold": 35}, job=True)

            assert _get_scan(p["name"]) is None

    def test_boot_pool_not_due(self):
        boot_pool_name = call("boot.pool_name")
        scan = _get_scan(boot_pool_name)

        call("zpool.scrub.run", {"pool_name": boot_pool_name, "action": "START", "threshold": 1000}, job=True)

        assert _get_scan(boot_pool_name) == scan


class TestLegacyScrub:
    """pool.scrub.scrub calls scrub_pool directly, without START validation."""

    @pytest.fixture(autouse=True)
    def _cancel_active_scrub(self, shared_pool):
        yield
        _cancel_scrub(shared_pool["name"])

    def test_start_waits_for_finish(self, shared_pool):
        name = shared_pool["name"]

        job_id = call("pool.scrub.scrub", name, "START")
        call("core.job_wait", job_id, job=True)

        assert _get_scan(name)["state"] == "FINISHED"
        assert call("core.get_jobs", [["id", "=", job_id]], {"get": True})["progress"] == {
            "percent": 100,
            "description": "Scrub finished",
            "extra": None,
        }

    def test_start_while_scrubbing(self, shared_pool):
        name = shared_pool["name"]

        _start_scrub_bg(name)

        with pytest.raises(ClientException, match="'test': scrub already in progress"):
            call("pool.scrub.scrub", name, "START", job=True)


class TestThreshold:
    """Verify that threshold logic skips scrubs when one ran recently."""

    def test_scrub_not_due_after_recent_scrub(self, shared_pool):
        """A scrub that just finished should prevent another START within the threshold."""
        name = shared_pool["name"]

        # Use threshold=0 so the scrub actually runs on a fresh pool.
        call("zpool.scrub.run", {
            "pool_name": name,
            "action": "START",
            "threshold": 0,
        }, job=True)

        scan = _get_scan(name)
        assert scan["state"] == "FINISHED"
        end_time_before = scan["end_time"]

        # A second START with threshold=35 should be silently skipped
        # (run_impl swallows ZpoolScrubNotDueException).
        call("zpool.scrub.run", {
            "pool_name": name,
            "action": "START",
            "threshold": 35,
        }, job=True)

        assert _get_scan(name)["end_time"] == end_time_before

    def test_threshold_zero_always_scrubs(self, shared_pool):
        """threshold=0 means the scrub is always due."""
        name = shared_pool["name"]

        call("zpool.scrub.run", {
            "pool_name": name,
            "action": "START",
            "threshold": 0,
        }, job=True)

        first_end = _get_scan(name)["end_time"]

        call("zpool.scrub.run", {
            "pool_name": name,
            "action": "START",
            "threshold": 0,
        }, job=True)

        second_end = _get_scan(name)["end_time"]
        assert second_end >= first_end


class TestPauseCancelBypassValidation:
    """PAUSE and CANCEL must not go through threshold/health validation."""

    @pytest.mark.parametrize("action", ["PAUSE", "CANCEL"])
    def test_action_skips_threshold_check(self, shared_pool, action):
        """PAUSE/CANCEL should succeed even if threshold would block a START."""
        name = shared_pool["name"]

        _start_scrub_bg(name)

        # Act with a huge threshold — should NOT fail with "not due".
        call("zpool.scrub.run", {
            "pool_name": name,
            "action": action,
            "threshold": 9999,
        }, job=True)

        scan = _get_scan(name)
        if action == "PAUSE":
            assert scan["state"] == "SCANNING"
            assert scan["pause"] is not None
            _cancel_scrub(name)
        else:
            assert scan["state"] == "CANCELED"


def test_start_creates_scrub_started_alert(shared_pool):
    name = shared_pool["name"]

    try:
        with suspended_scan_progress():  # so that the scan doesn't end before we have the chance to observe the alert
            call("zpool.scrub.run", {
                "pool_name": name,
                "action": "START",
                "threshold": 0,
            })

            alerts = wait_for_alerts_by_class("ScrubStarted")
            assert [a["args"] for a in alerts] == [name], alerts
    finally:
        _cancel_scrub(name)


@pytest.fixture(scope="class")
def resilvering_pool():
    with another_pool({"name": "test_resilver"}) as p:
        _fill_pool(p["name"], _TOPOLOGY_FILL_MIB)
        new_disk = call("disk.get_unused")[0]["devname"]
        with suspended_scan_progress():
            ssh(f"zpool attach -f {p['name']} {p['topology']['data'][0]['path']} /dev/{new_disk}")
            yield p


class TestResilverInProgress:
    def test_start_is_skipped(self, resilvering_pool):
        name = resilvering_pool["name"]

        call("zpool.scrub.run", {"pool_name": name, "action": "START", "threshold": 0}, job=True)

        scan = _get_scan(name)
        assert scan["function"] == "RESILVER"
        assert scan["state"] == "SCANNING"

    def test_legacy_start_fails(self, resilvering_pool):
        with pytest.raises(ClientException, match="'test_resilver': resilver in progress"):
            call("pool.scrub.scrub", resilvering_pool["name"], "START", job=True)
