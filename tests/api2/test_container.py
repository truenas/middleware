import contextlib
import itertools
import json
import re
import textwrap
import time

import pytest
import websocket

from truenas_api_client import ClientException, ValidationErrors
from middlewared.test.integration.assets.account import (
    group as account_group,
    unprivileged_user,
    user as account_user,
)
from middlewared.test.integration.assets.container import (
    ALPINE_IMAGE_NAME,
    UBUNTU_IMAGE_NAME,
    VIRSH,
    configure_bridge,
    container,
    filesystem_device,
    get_mountpoint,
    nsenter,
    resolve_image,
)
from middlewared.test.integration.assets.pool import another_pool, pool
from middlewared.test.integration.utils import call, client, host, ssh, websocket_url

# Capabilities necessary to launch a basic LXC container from linuxcontainers.org
BASIC_CAPABILITIES = {
    # Capabilities enabled in a default docker container
    "chown": True,
    "dac_override": True,
    "fowner": True,
    "fsetid": True,
    "kill": True,
    "setgid": True,
    "setuid": True,
    "setpcap": True,
    "net_bind_service": True,
    "net_raw": True,
    "sys_chroot": True,
    "mknod": True,
    "audit_write": True,
    "setfcap": True,
    # systemd needs this to do `mount`
    "sys_admin": True,
}


def script_output(container):
    for i in range(30):
        result = ssh(
            nsenter(container, "cat /log"), check=False, complete_response=True
        )
        if result["returncode"] == 0:
            return result["stdout"]

        time.sleep(1)

    assert False, result["output"]


def bounding_set(capsh_print):
    return re.search("Bounding set =(.*)", capsh_print).group(1).strip().split(",")


def dataset_exists(dataset):
    # Asked over ssh so the test does not depend on how the dataset API treats
    # datasets under .truenas_containers.
    return (
        ssh(f"zfs list {dataset}", check=False, complete_response=True)["returncode"] == 0
    )


@pytest.fixture(scope="module", autouse=True)
def bridge():
    configure_bridge()


@pytest.fixture(scope="module")
def ubuntu_image():
    yield resolve_image(UBUNTU_IMAGE_NAME)


@pytest.fixture(scope="module")
def alpine_image():
    yield resolve_image(ALPINE_IMAGE_NAME)


@pytest.fixture(scope="function")
def ubuntu_container(ubuntu_image):
    with container(ubuntu_image) as c:
        yield c


@pytest.fixture(scope="function")
def started_ubuntu_container(ubuntu_container):
    call("container.start", ubuntu_container["id"])

    container = call("container.get_instance", ubuntu_container["id"])
    assert container["status"]["state"] == "RUNNING"

    yield container


def test_container_stop(started_ubuntu_container):
    call("container.stop", started_ubuntu_container["id"], job=True)

    container = call("container.get_instance", started_ubuntu_container["id"])
    assert container["status"]["state"] == "STOPPED"
    assert container["status"]["pid"] is None
    assert (
        ssh(
            f"ps -p {started_ubuntu_container['status']['pid']}",
            check=False,
            complete_response=True,
        )["returncode"]
        == 1
    )


def test_container_stop_systemd_without_initctl():
    with container(resolve_image("ubuntu:resolute:amd64:default"), start=True) as c:
        ssh(nsenter(c, "test ! -e /run/initctl -a ! -e /dev/initctl"))

        call("container.stop", c["id"], job=True)

        assert call("container.get_instance", c["id"])["status"]["state"] == "STOPPED"


def test_container_update(started_ubuntu_container):
    call(
        "container.update",
        started_ubuntu_container["id"],
        {"init": "/bin/sleep infinity"},
    )

    container = call("container.get_instance", started_ubuntu_container["id"])
    assert "/sbin/init" in ssh(nsenter(container, "ps -p 1 -o args"))

    call("container.stop", started_ubuntu_container["id"], job=True)

    call("container.start", started_ubuntu_container["id"])

    container = call("container.get_instance", started_ubuntu_container["id"])
    assert "sleep infinity" in ssh(nsenter(container, "ps -p 1 -o args"))


def test_container_memory(ubuntu_image):
    mem_total = "awk '/^MemTotal:/ {print $2}' /proc/meminfo"
    with container(ubuntu_image, {"memory": 512}, start=True) as c:
        assert ssh(nsenter(c, mem_total)).strip() == "524288"

        call("container.stop", c["id"], job=True)
        call("container.update", c["id"], {"memory": None})
        call("container.start", c["id"])

        c = call("container.get_instance", c["id"])
        host_kib = int(ssh(mem_total).strip())
        assert ssh(nsenter(c, mem_total)).strip() == str((host_kib // 1024) * 1024)


def test_container_rename(ubuntu_container):
    old_dataset = ubuntu_container["dataset"]
    new_name = "renamed-container"

    call("container.update", ubuntu_container["id"], {"name": new_name})

    updated = call("container.get_instance", ubuntu_container["id"])
    assert updated["name"] == new_name
    expected_dataset = old_dataset[: old_dataset.rfind("/") + 1] + new_name
    assert updated["dataset"] == expected_dataset
    # Verify ZFS dataset actually exists at new path
    result = call(
        "zfs.resource.list",
        {"paths": [expected_dataset], "properties": ["mountpoint"]},
    )
    assert result, f"ZFS dataset {expected_dataset!r} does not exist after rename"


def assert_hostname_configured(container):
    # container.start only logs a warning if it cannot set these, so check the rootfs directly
    mountpoint = get_mountpoint(container["dataset"])
    assert ssh(f"cat {mountpoint}/etc/hostname").strip() == container["name"]
    hosts = ssh(f"cat {mountpoint}/etc/hosts").splitlines()
    assert [line for line in hosts if line.split()[:1] == ["127.0.1.1"]] == [f"127.0.1.1\t{container['name']}"]


def test_container_hostname(started_ubuntu_container):
    assert_hostname_configured(started_ubuntu_container)


def test_container_hostname_after_rename(ubuntu_container):
    call("container.update", ubuntu_container["id"], {"name": "renamed-hostname"})
    call("container.start", ubuntu_container["id"])

    assert_hostname_configured(call("container.get_instance", ubuntu_container["id"]))


def test_container_delete_running_refused(started_ubuntu_container):
    with pytest.raises(ClientException) as exc_info:
        call("container.delete", started_ubuntu_container["id"], job=True)

    assert "Stop it first" in str(exc_info.value)

    container = call("container.get_instance", started_ubuntu_container["id"])
    assert container["status"]["state"] == "RUNNING"
    assert call(
        "zfs.resource.list", {"paths": [container["dataset"]], "properties": None}
    )


def test_container_delete_running_force(started_ubuntu_container):
    container = started_ubuntu_container

    call("container.delete", container["id"], {"force": True}, job=True)

    assert not call("container.query", [["id", "=", container["id"]]])
    assert not call(
        "zfs.resource.list", {"paths": [container["dataset"]], "properties": None}
    )
    assert container["uuid"] not in ssh(f"{VIRSH} list --all")


def test_container_delete_with_snapshot_refused(ubuntu_container):
    # Taken over ssh so the test does not depend on how the snapshot API treats
    # datasets under .truenas_containers.
    snapshot = f"{ubuntu_container['dataset']}@test"
    ssh(f"zfs snapshot {snapshot}")
    try:
        with pytest.raises(ClientException) as exc_info:
            call("container.delete", ubuntu_container["id"], job=True)

        assert "snapshot(s)" in str(exc_info.value)
        assert call("container.query", [["id", "=", ubuntu_container["id"]]])
        assert dataset_exists(ubuntu_container["dataset"])
    finally:
        ssh(f"zfs destroy {snapshot}")


def test_container_delete_with_child_dataset_refused(ubuntu_container):
    child = f"{ubuntu_container['dataset']}/child"
    ssh(f"zfs create {child}")
    try:
        with pytest.raises(ClientException) as exc_info:
            call("container.delete", ubuntu_container["id"], job=True)

        assert "child datasets" in str(exc_info.value)
        assert call("container.query", [["id", "=", ubuntu_container["id"]]])
        assert dataset_exists(ubuntu_container["dataset"])
    finally:
        ssh(f"zfs destroy {child}")


def test_container_delete_refused_keeps_libvirt_state(started_ubuntu_container):
    # A libvirt domain only exists once the container has been started, so the
    # container is started (by the fixture) and stopped to have state that a
    # refused delete could destroy.
    container = started_ubuntu_container
    call("container.stop", container["id"], job=True)
    assert container["uuid"] in ssh(f"{VIRSH} list --all")

    snapshot = f"{container['dataset']}@test"
    ssh(f"zfs snapshot {snapshot}")
    try:
        with pytest.raises(ClientException) as exc_info:
            call("container.delete", container["id"], job=True)

        assert "snapshot(s)" in str(exc_info.value)

        # A refused delete must not touch libvirt, so the container is left exactly as
        # it was and still starts.
        assert container["uuid"] in ssh(f"{VIRSH} list --all")
        call("container.start", container["id"])
        assert (
            call("container.get_instance", container["id"])["status"]["state"]
            == "RUNNING"
        )
        call("container.stop", container["id"], job=True)
    finally:
        ssh(f"zfs destroy {snapshot}")


def test_container_delete_recursive(ubuntu_container):
    container = ubuntu_container
    ssh(f"zfs create {container['dataset']}/child")
    ssh(f"zfs snapshot {container['dataset']}@test")

    call("container.delete", container["id"], {"recursive": True}, job=True)

    assert not call("container.query", [["id", "=", container["id"]]])
    assert not dataset_exists(container["dataset"])
    assert container["uuid"] not in ssh(f"{VIRSH} list --all")


def test_container_stop_force_after_timeout(ubuntu_container):
    container = ubuntu_container

    call(
        "container.update",
        container["id"],
        {"init": "/bin/sleep infinity", "shutdown_timeout": 5},
    )

    call("container.start", container["id"])
    container = call("container.get_instance", container["id"])
    assert container["status"]["state"] == "RUNNING"

    # Process with PID=1 ignores SIGTERM if it is not init
    with pytest.raises(ClientException, match="did not stop within 5 seconds"):
        call("container.stop", container["id"], job=True)
    container = call("container.get_instance", container["id"])
    assert container["status"]["state"] == "RUNNING"

    call("container.stop", container["id"], {"force_after_timeout": True}, job=True)
    container = call("container.get_instance", container["id"])
    assert container["status"]["state"] == "STOPPED"


def test_container_shell_alpine(alpine_image):
    # NAS-140496: Alpine images do not ship capsh, so the capsh wrapper
    # produced by container.nsenter must run on the host before nsenter
    # switches into the container's mount namespace. Since Alpine lacks
    # capsh (the tool test_capabilities uses to validate Ubuntu), verify
    # the security claim — capsh's bounding-set drop applied on the host
    # survives execve + the nsenter namespace switch — by reading CapBnd
    # from /proc/self/status in the final shell and decoding it on the
    # host side.
    with container(
        alpine_image,
        {"capabilities_state": {"lease": False}},
        start=True,
    ) as c:
        assert "alpine" in ssh(nsenter(c, "cat /etc/os-release")).lower()

        status = ssh(nsenter(c, "cat /proc/self/status"))
        cap_bnd = re.search(r"^CapBnd:\s+([0-9a-fA-F]+)", status, re.MULTILINE).group(1)
        # Alpine has no capsh; decode on the host.
        # Output: "0x00000...=cap_chown,cap_dac_override,..."
        decoded = ssh(f"/sbin/capsh --decode={cap_bnd}").strip()
        caps = decoded.split("=", 1)[1].split(",")

        # Explicitly dropped via capabilities_state -> must be absent.
        assert "cap_lease" not in caps, f"CAP_LEASE survived drop: {decoded}"
        # Not dropped by DEFAULT policy -> must still be present. Confirms
        # we aren't over-dropping on the host-side capsh path.
        assert "cap_chown" in caps, f"CAP_CHOWN unexpectedly missing: {decoded}"


def _container_shell_output(container_id, token, command):
    ws = websocket.create_connection(websocket_url() + "/websocket/shell")
    try:
        ws.send(
            json.dumps(
                {
                    "token": token,
                    "options": {
                        "container_id": container_id,
                        "command": command,
                    },
                }
            )
        )
        _, msg = ws.recv_data()
        assert json.loads(msg.decode())["msg"] == "connected", msg

        data = ""
        ws.settimeout(30)
        for _ in range(60):
            try:
                _, msg = ws.recv_data()
            except Exception as e:
                print(e)
                break

            data += msg.decode("ascii", "ignore")

        return data.replace("\x03", "")
    finally:
        ws.close()


def test_container_shell(started_ubuntu_container):
    mountpoint = get_mountpoint(started_ubuntu_container["dataset"])
    ssh(f"touch {mountpoint}/mnt/canary")
    token = call("auth.generate_token", 300, {}, False)
    data = _container_shell_output(started_ubuntu_container["id"], token, "ls /mnt")
    assert data.strip().split()[-1] == "canary"


def test_container_shell_non_root_user(started_ubuntu_container):
    # A root token already gets /root as its home, so only a non-root user shows whether the
    # container shell leaks the caller's host home directory.
    with unprivileged_user(
        username="ctrshelluser",
        group_name="ctrshellusers",
        privilege_name="Container shell users",
        web_shell=True,
        roles=["CONTAINER_WRITE"],
    ) as u:
        try:
            with client(auth=(u.username, u.password)) as c:
                token = c.call("auth.generate_token", 300, {}, False)

            data = _container_shell_output(
                started_ubuntu_container["id"], token, 'echo "HOME=$HOME"; echo "CWD=$(pwd)"'
            )
            lines = data.split()
            assert "HOME=/root" in lines, data
            assert "CWD=/" in lines, data
        finally:
            # Give middleware time to kill the shell before the user's home dataset is destroyed.
            time.sleep(5)


@pytest.fixture(scope="module")
def idmap_slice_1_container(ubuntu_image):
    # A container that uses idmap slice 2 to test idmap slice auto-allocation
    with container(
        ubuntu_image,
        {
            "name": "idmap-slice-1",
            "idmap": {"type": "ISOLATED", "slice": 1},
        },
        True,
    ):
        yield


@pytest.mark.parametrize(
    "target,config",
    [
        (0, None),
        (2147000001, {"type": "DEFAULT"}),
        (2147000001 + 65536, {"type": "ISOLATED", "slice": 1}),
        (2147000001 + 65536 * 2, {"type": "ISOLATED", "slice": None}),
    ],
)
def test_idmap(ubuntu_image, idmap_slice_1_container, target, config):
    with container(
        ubuntu_image,
        {
            "idmap": config,
        },
        True,
    ) as c:
        assert ssh(
            f"ps -p {c['status']['pid']} -o uid,gid --no-headers"
        ).strip().split() == [
            str(target),
            str(target),
        ]

        mountpoint = get_mountpoint(c["dataset"])
        ssh(f"mkdir {mountpoint}/playground")
        ssh(nsenter(c, "touch /playground/canary"))
        assert ssh(
            f"stat -c '%u %g' {mountpoint}/playground/canary"
        ).strip().split() == ["0", "0"]


def _stat_inside(container_dict, path):
    return ssh(nsenter(container_dict, f"stat -c '%u %g' {path}")).strip()


@contextlib.contextmanager
def bind_share_with_file(uid, gid, fname="file"):
    # idmap passthroughs only take effect for mounts that DON'T have a mount
    # idmap of their own (FilesystemDevice bind-mounts). The rootfs gets a
    # matched X-mount.idmap, which forces an identity round-trip and hides
    # the userns mapping. So tests that verify non-DIRECT / ISOLATED behavior
    # must use a bind-mount source, not files written into the rootfs dataset.
    share = f"/mnt/{pool}/idmap_share_{uid}_{gid}"
    try:
        ssh(f"rm -rf {share}")
        ssh(f"mkdir -p {share}")
        ssh(f": > {share}/{fname} && chown {uid}:{gid} {share}/{fname}")
        yield share
    finally:
        ssh(f"rm -rf {share}")


def test_default_idmap_passes_apps_user_through(ubuntu_image):
    # By default builtin sync sets userns_idmap='DIRECT' on the apps user (568)
    # and apps group (568). DEFAULT idmap should honor those passthroughs so
    # host UID/GID 568 is visible as the same 568 inside the container via a
    # FilesystemDevice bind-mount (where the userns extent actually decides
    # the visible UID, not the rootfs's identity round-trip).
    with bind_share_with_file(568, 568, fname="apps_file") as share:
        with container(ubuntu_image, {"idmap": {"type": "DEFAULT"}}) as c:
            with filesystem_device(c["id"], share, "/share"):
                call("container.start", c["id"])
                c = call("container.get_instance", c["id"])
                assert c["status"]["state"] == "RUNNING"
                assert _stat_inside(c, "/share/apps_file") == "568 568"


def test_default_idmap_picks_up_custom_user_direct(ubuntu_image):
    with account_group({"name": "idmap_grp"}) as g:
        with account_user(
            {
                "username": "idmap_user",
                "full_name": "idmap user",
                "group": g["id"],
                "random_password": True,
            }
        ) as u:
            uid, gid = u["uid"], g["gid"]
            call("user.update", u["id"], {"userns_idmap": "DIRECT"})
            call("group.update", g["id"], {"userns_idmap": "DIRECT"})

            with bind_share_with_file(uid, gid) as share:
                with container(ubuntu_image, {"idmap": {"type": "DEFAULT"}}) as c:
                    with filesystem_device(c["id"], share, "/share"):
                        call("container.start", c["id"])
                        c = call("container.get_instance", c["id"])
                        assert c["status"]["state"] == "RUNNING"
                        assert _stat_inside(c, "/share/file") == f"{uid} {gid}"


def test_default_idmap_picks_up_custom_user_numeric(ubuntu_image):
    target = 8675309
    with account_user(
        {
            "username": "idmap_numeric",
            "full_name": "idmap numeric",
            "group_create": True,
            "random_password": True,
        }
    ) as u:
        uid = u["uid"]
        call("user.update", u["id"], {"userns_idmap": target})

        with bind_share_with_file(uid, 0) as share:
            with container(ubuntu_image, {"idmap": {"type": "DEFAULT"}}) as c:
                with filesystem_device(c["id"], share, "/share"):
                    call("container.start", c["id"])
                    c = call("container.get_instance", c["id"])
                    assert c["status"]["state"] == "RUNNING"
                    assert _stat_inside(c, "/share/file").split()[0] == str(target)


def test_isolated_idmap_ignores_account_passthrough(ubuntu_image):
    # ISOLATED's userns has no extent covering host kuid/kgid 568, so a
    # bind-mounted file at 568:568 must not show as 568:568 inside.
    with bind_share_with_file(568, 568, fname="apps_file") as share:
        with container(
            ubuntu_image, {"idmap": {"type": "ISOLATED", "slice": 1}}
        ) as c:
            with filesystem_device(c["id"], share, "/share"):
                call("container.start", c["id"])
                c = call("container.get_instance", c["id"])
                assert c["status"]["state"] == "RUNNING"
                inside = _stat_inside(c, "/share/apps_file")
                assert inside != "568 568", (
                    f"ISOLATED container leaked apps passthrough: {inside}"
                )


@pytest.mark.parametrize(
    "configuration,has",
    [
        ({}, True),
        ({"capabilities_state": {"lease": False}}, False),
        ({"capabilities_policy": "ALLOW"}, True),
        (
            {"capabilities_policy": "ALLOW", "capabilities_state": {"lease": False}},
            False,
        ),
        (
            {
                "capabilities_policy": "DENY",
                "capabilities_state": {**BASIC_CAPABILITIES},
            },
            False,
        ),
        (
            {
                "capabilities_policy": "DENY",
                "capabilities_state": {**BASIC_CAPABILITIES, "lease": True},
            },
            True,
        ),
    ],
)
def test_capabilities(ubuntu_image, configuration, has):
    with container(
        ubuntu_image,
        configuration,
        True,
        startup_script=textwrap.dedent("""\
        #!/bin/sh
        capsh --print
    """),
    ) as c:
        s = script_output(c)

        if has:
            assert "cap_lease" in bounding_set(s)
        else:
            assert "cap_lease" not in bounding_set(s)

        def normalize(output):
            # `groups=0(root)` vs `groups=`
            output = re.sub("groups=(.*)", "", output)
            # The nsexec entry path deliberately sets PR_SET_NO_NEW_PRIVS so
            # setuid binaries inside the rootfs can't gain caps the entered
            # shell doesn't already hold; the container init does not. This
            # test is about capability equality, not securebits, so mask
            # the differing flag.
            output = re.sub(r"no-new-privs=\d", "no-new-privs=X", output)
            return output

        # Ensure that the process launched with `nsenter` has the same capabilities as container init process
        assert normalize(ssh(nsenter(c, "capsh --print"))) == normalize(s)


def test_network(ubuntu_container):
    call("container.device.create", {"container": ubuntu_container["id"], "attributes": {"dtype": "NIC"}})
    call("container.start", ubuntu_container["id"])
    for i in itertools.count(1):
        try:
            assert ssh(nsenter(ubuntu_container, f"ping -c 1 {host().ip}"))
            assert ssh(nsenter(ubuntu_container, "ping -c 1 8.8.8.8"))
            assert "inet " in ssh(
                nsenter(ubuntu_container, "ip -4 addr show dev eth0")
            )
            break
        except AssertionError:
            if i > 30:
                raise

            time.sleep(1)


def test_container_on_another_pool(ubuntu_image):
    with another_pool() as p:
        with container(ubuntu_image, {"pool": p["name"]}, True):
            pass


def test_incorrect_image(ubuntu_image):
    with pytest.raises(ValidationErrors) as ve:
        with container({**ubuntu_image, "name": ubuntu_image["name"] + "_"}):
            pass

    assert ve.value.errors[0].attribute == "container_create.image.name"


def test_incorrect_image_version(ubuntu_image):
    with pytest.raises(ValidationErrors) as ve:
        with container({**ubuntu_image, "version": ubuntu_image["version"] + "_"}):
            pass

    assert ve.value.errors[0].attribute == "container_create.image.version"


def test_container_device_nic_crud(ubuntu_container):
    device = call(
        "container.device.create",
        {
            "container": ubuntu_container["id"],
            "attributes": {"dtype": "NIC"},
        },
    )
    try:
        assert device["attributes"]["dtype"] == "NIC"
        assert device["attributes"]["mac"]  # auto-generated
    finally:
        call("container.device.delete", device["id"])


# Chokepoint lockdown — non-root host users (e.g. apps UID 568) must not be
# able to traverse the on-disk container rootfs paths, since UIDs inside the
# container collide with real host accounts (DEFAULT idmap passthrough).

CONTAINERS_CHOKEPOINT = "/mnt/.truenas_containers"


def _chokepoint_perms(path):
    st = call("filesystem.stat", path)
    return st["mode"] & 0o7777, st["uid"], st["gid"]


def test_truenas_containers_chokepoint_locked(started_ubuntu_container):
    assert _chokepoint_perms(CONTAINERS_CHOKEPOINT) == (0o700, 0, 0)


def test_apps_user_cannot_traverse_containers(started_ubuntu_container):
    result = ssh(
        f"runuser -u apps -- ls {CONTAINERS_CHOKEPOINT}/",
        check=False,
        complete_response=True,
    )
    assert result["returncode"] != 0
    assert "Permission denied" in result["stderr"]


def test_root_retains_access_containers(started_ubuntu_container):
    listing = ssh(f"ls {CONTAINERS_CHOKEPOINT}/")
    assert pool in listing.split()


def test_drift_repair_containers(started_ubuntu_container):
    # Simulate an admin loosening perms, then confirm the next container
    # lifecycle op re-tightens the chokepoint via the drift-repair hook
    # in lifecycle.py::start().
    ssh(f"chmod 0755 {CONTAINERS_CHOKEPOINT}")

    call("container.stop", started_ubuntu_container["id"], job=True)
    call("container.start", started_ubuntu_container["id"])

    assert _chokepoint_perms(CONTAINERS_CHOKEPOINT) == (0o700, 0, 0)


# /run/truenas_containers/root/ is the idmapped-bind-mount parent. libvirt_lxc
# switches to mapped-root (host uid CONTAINER_ROOT_UID + slice * IDMAP_COUNT)
# *before* the pivot_root setup that creates <UUID>/.oldroot, so it needs
# search permission on this parent dir while running as the mapped uid -- not
# host root. We grant exactly that via a POSIX1E ACL with `user:<uid>:--x`
# entries for every *possible* container-root host uid (the set is static --
# slice space is [0, 1000) and ContainerXID ge=1 rules out any other value).
# The legacy mode bits show 0o710: MASK in the group triad gates the named
# entries to --x.

IDMAPPED_ROOT_CHOKEPOINT = "/run/truenas_containers/root"
CONTAINER_ROOT_UID = 2147000001
IDMAP_COUNT = 65536
EXPECTED_NAMED_UIDS = frozenset(
    CONTAINER_ROOT_UID + n * IDMAP_COUNT for n in range(1000)
)


def _named_user_uids_in_acl(path):
    out = ssh(f"getfacl --absolute-names --omit-header {path}")
    uids = []
    for line in out.splitlines():
        line = line.strip()
        if line.startswith("user:") and line != "user::rwx":
            # form: "user:<uid>:--x"
            uids.append(int(line.split(":")[1]))
    return uids


def test_idmapped_root_chokepoint_locked():
    # Static ACL: 1000 named-USER `--x` entries + MASK=--x; mode shows 0o710
    # because MASK occupies the legacy group triad.
    mode, uid, gid = _chokepoint_perms(IDMAPPED_ROOT_CHOKEPOINT)
    assert (uid, gid) == (0, 0)
    assert mode == 0o710
    assert frozenset(_named_user_uids_in_acl(IDMAPPED_ROOT_CHOKEPOINT)) == EXPECTED_NAMED_UIDS


def test_apps_user_cannot_traverse_idmapped_root():
    result = ssh(
        f"runuser -u apps -- ls {IDMAPPED_ROOT_CHOKEPOINT}/",
        check=False,
        complete_response=True,
    )
    assert result["returncode"] != 0
    assert "Permission denied" in result["stderr"]


def test_apps_user_cannot_plant_in_running_container_tmp(started_ubuntu_container):
    # The actual threat model: a non-root host user MUST NOT be able to write
    # into a running container's /tmp (0o1777, world-writable from the idmap
    # view). Blocked by ACL on the parent denying traversal.
    uuid = started_ubuntu_container["uuid"]
    result = ssh(
        f"runuser -u apps -- touch {IDMAPPED_ROOT_CHOKEPOINT}/{uuid}/tmp/pwned",
        check=False,
        complete_response=True,
    )
    assert result["returncode"] != 0
    assert "Permission denied" in result["stderr"]


def test_root_retains_access_idmapped_root(started_ubuntu_container):
    # Real host root has CAP_DAC_OVERRIDE / CAP_DAC_READ_SEARCH so it can
    # traverse and list regardless of the ACL.
    listing = ssh(f"ls {IDMAPPED_ROOT_CHOKEPOINT}/")
    assert started_ubuntu_container["uuid"] in listing.split()


def test_drift_repair_idmapped_root(started_ubuntu_container):
    # Wipe ACL + open mode bits, then bounce the container -- the start path
    # re-applies the static ACL.
    ssh(f"setfacl -b {IDMAPPED_ROOT_CHOKEPOINT}")
    ssh(f"chmod 0755 {IDMAPPED_ROOT_CHOKEPOINT}")

    call("container.stop", started_ubuntu_container["id"], job=True)
    call("container.start", started_ubuntu_container["id"])

    mode, uid, gid = _chokepoint_perms(IDMAPPED_ROOT_CHOKEPOINT)
    assert (uid, gid) == (0, 0)
    assert mode == 0o710
    assert frozenset(_named_user_uids_in_acl(IDMAPPED_ROOT_CHOKEPOINT)) == EXPECTED_NAMED_UIDS
