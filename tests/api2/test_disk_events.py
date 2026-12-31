import time

from middlewared.test.integration.utils import call, ssh
from middlewared.test.integration.utils.poll import poll


def disk_row(name):
    return call("datastore.query", "storage.disk", [["disk_name", "=", name]], {"get": True})


def test_udev_add_event_syncs_disk():
    name = call("disk.get_unused")[0]["name"]
    row = disk_row(name)
    call("datastore.update", "storage.disk", row["disk_identifier"], {"disk_size": "1"})

    ssh(f"udevadm trigger --action=add /dev/{name}")

    poll(
        lambda: disk_row(name)["disk_size"],
        condition=lambda size: size == row["disk_size"],
        timeout=30,
        message=f"udev add event did not sync {name}",
    )


def test_udev_change_event_syncs_size():
    name = call("disk.get_unused")[0]["name"]
    row = disk_row(name)
    call("datastore.update", "storage.disk", row["disk_identifier"], {"disk_size": "1"})

    ssh(f"udevadm trigger --action=change /dev/{name}")

    poll(
        lambda: disk_row(name)["disk_size"],
        condition=lambda size: size == row["disk_size"],
        timeout=30,
        message=f"udev change event did not sync {name} size",
    )


def test_udev_remove_event_expires_disk():
    name = call("disk.get_unused")[0]["name"]
    identifier = disk_row(name)["disk_identifier"]
    # Test boxes always have SCSI (sd*) disks, which the kernel can detach and rescan.
    assert ssh(f"test -e /sys/block/{name}/device/delete && echo ok").strip() == "ok", name
    host = ssh(f"readlink -f /sys/block/{name}").split("/host")[1].split("/")[0]

    ssh(f"echo 1 > /sys/block/{name}/device/delete")
    try:
        poll(
            lambda: disk_row(name)["disk_expiretime"],
            timeout=60,
            message=f"removed disk {name} was not expired",
        )
        assert identifier not in {d["identifier"] for d in call("disk.query")}
    finally:
        ssh(f"echo '- - -' > /sys/class/scsi_host/host{host}/scan")

    poll(
        lambda: identifier in {d["identifier"] for d in call("disk.query")},
        timeout=60,
        message=f"re-added disk {name} did not come back",
    )
    row = call("datastore.query", "storage.disk", [["disk_identifier", "=", identifier]], {"get": True})
    assert row["disk_expiretime"] is None

    fenced = call("failover.fenced.run_info")
    if fenced["running"]:
        # fenced does not hold the re-added disk until it looks for the disks again
        call("failover.fenced.signal", {"reload": True})
        poll(
            lambda: str(fenced["pid"]) in ssh(f"fuser /dev/{row['disk_name']}", check=False).split(),
            timeout=60,
            message=f"fenced does not hold the re-added disk {row['disk_name']}",
        )
