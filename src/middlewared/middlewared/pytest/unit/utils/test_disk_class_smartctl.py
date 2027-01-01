import subprocess

from middlewared.utils.disks_.disk_class import DiskEntry


def _fake_disk(monkeypatch, returncode=0, stdout="{}"):
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, returncode, stdout=stdout, stderr="")

    # Do not probe /sys for a real device or HBA translation layer in unit tests.
    monkeypatch.setattr(DiskEntry, "translation", property(lambda self: None))
    monkeypatch.setattr("middlewared.utils.disks_.disk_class.subprocess.run", fake_run)
    return DiskEntry(name="sda", devpath="/dev/sda"), calls


def test_smartctl_info_skip_standby(monkeypatch):
    disk, calls = _fake_disk(monkeypatch)
    disk.smartctl_info(return_json=True, raise_alert=False, skip_standby=True)
    assert calls == [["smartctl", "-n", "standby", "-x", "/dev/sda", "-jc"]]


def test_smartctl_info_default_does_not_skip_standby(monkeypatch):
    disk, calls = _fake_disk(monkeypatch)
    disk.smartctl_info()
    assert calls == [["smartctl", "-x", "/dev/sda"]]


def test_smartctl_info_skip_standby_returns_standby_json(monkeypatch):
    """smartctl -n standby exits 2 with valid JSON; raise_alert=False must return it."""
    disk, calls = _fake_disk(
        monkeypatch, returncode=2, stdout='{"smartctl": {"exit_status": 2}}'
    )
    data = disk.smartctl_info(return_json=True, raise_alert=False, skip_standby=True)
    assert data == {"smartctl": {"exit_status": 2}}
    assert calls == [["smartctl", "-n", "standby", "-x", "/dev/sda", "-jc"]]
