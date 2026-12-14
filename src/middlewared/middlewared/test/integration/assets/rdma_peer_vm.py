"""A Linux guest on the TrueNAS under test that acts as an RDMA (Soft-RoCE) peer.

Integration tests use it as the far end of an RDMA link: a fake ES24N shelf (``assets/es24n.py``) or,
later, an iSER or NVMe-oF peer. The TrueNAS under test must support nested virtualization and have
``rdma_rxe``. HA systems are not supported.

Layout of one data link (``rdma_link``)::

    TrueNAS: rxe on vethrpN <-veth-> vnetrpN, a member of bridge brM <-> guest virtio NIC (+ rxe)

rxe cannot sit on a bridge created through the API, hence the veth pair. The bridge end is named
``vnet...`` because ``interface.sync`` removes bridge members it does not know, except VM taps.

Every setup first removes what an interrupted run may have left under the same names (VMs, clones,
bridges, links), so one failed run does not break the next.

The guest is reached over a management bridge that has a static address on the TrueNAS. The guest
has no internet access: whatever it needs is copied into its disk before it boots (``files``).
"""

import base64
import contextlib
import dataclasses
import io
import ipaddress
import shlex
import tarfile
import textwrap

from middlewared.test.integration.utils import call, ssh

__all__ = ["GuestNIC", "RdmaPeerVM", "bridge", "guest_image", "rdma_link", "rdma_peer_vm"]

IMAGE_URL = "https://cloud-images.ubuntu.com/questing/current/questing-server-cloudimg-amd64.img"
# On the TrueNAS under test. The image authorizes it for root.
GUEST_KEY = "/root/.ssh/rdma_peer_vm"
GUEST_SSH = (
    f"ssh -i {GUEST_KEY} -o BatchMode=yes -o ConnectTimeout=3 -o StrictHostKeyChecking=no "
    "-o UserKnownHostsFile=/dev/null -o LogLevel=ERROR"
)


def run(script, **kwargs):
    """Run a POSIX shell script as root on the TrueNAS under test (root's login shell is zsh)."""
    return ssh(f"sh -c {shlex.quote(textwrap.dedent(script))}", **kwargs)


def _commit_network():
    call("interface.commit", {"rollback": True, "checkin_timeout": 60})
    call("interface.checkin")


def _delete_vms(name=None, disk=None):
    """Delete VMs called ``name``, or with a disk on zvol ``disk``."""
    for vm in call("vm.query"):
        paths = {device["attributes"].get("path") for device in vm["devices"]}
        if vm["name"] == name or f"/dev/zvol/{disk}" in paths:
            call("vm.delete", vm["id"], {"force": True})


def _delete_dataset(name):
    if call("pool.dataset.query", [["id", "=", name]]):
        call("pool.dataset.delete", name, {"recursive": True, "force": True})


@contextlib.contextmanager
def bridge(name, address=None, mtu=1500):
    """A bridge with no members created through the API, optionally with a host address ('a.b.c.d/nn')."""
    if call("interface.query", [["name", "=", name]]):
        call("interface.delete", name)
        _commit_network()
    aliases = []
    if address:
        interface = ipaddress.ip_interface(address)
        aliases = [{"type": "INET", "address": str(interface.ip), "netmask": interface.network.prefixlen}]
    call(
        "interface.create",
        {"type": "BRIDGE", "name": name, "bridge_members": [], "stp": False, "mtu": mtu, "aliases": aliases},
    )
    try:
        _commit_network()
        yield name
    finally:
        call("interface.delete", name)
        _commit_network()


@contextlib.contextmanager
def rdma_link(index, bridge_name, mtu=1500):
    """An rxe link on the TrueNAS whose far end is a member of ``bridge_name``.

    Yields what ``rdma.get_link_choices`` reports for it.
    """
    netdev, port, rxe = f"vethrp{index}", f"vnetrp{index}", f"rxerp{index}"
    try:
        run(f"""\
            rdma link delete {rxe} 2>/dev/null; ip link del {netdev} 2>/dev/null
            set -e
            modprobe -a rdma_rxe
            ip link add {netdev} mtu {mtu} type veth peer name {port} mtu {mtu}
            ip link set {port} master {bridge_name}
            ip link set {port} up
            ip link set {netdev} up
            rdma link add {rxe} type rxe netdev {netdev}
        """)
        yield {"rdma": rxe, "netdev": netdev}
    finally:
        run(f"rdma link delete {rxe}; ip link del {netdev}", check=False)


@contextlib.contextmanager
def _mounted_root(zvol):
    """Mount the root filesystem (partition 1) of a guest disk zvol on the TrueNAS."""
    loop, root = run(f"""\
        set -e
        for i in $(seq 40); do [ -e /dev/zvol/{zvol} ] && break; sleep 0.25; done
        loop=$(losetup -f --show -P /dev/zvol/{zvol})
        for i in $(seq 40); do [ -e ${{loop}}p1 ] && break; sleep 0.25; done
        root=$(mktemp -d /tmp/rdma-peer-root-XXXXXX)
        mount ${{loop}}p1 $root || {{ losetup -d $loop; rmdir $root; exit 1; }}
        echo $loop $root
    """).split()
    try:
        yield root
    finally:
        run(f"umount {root}; rmdir {root}; losetup -d {loop}")


def _put_files(root, files):
    """Copy ``files`` ({guest path: bytes or (bytes, mode)}) into the guest filesystem mounted at ``root``."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for path, content in files.items():
            content, mode = content if isinstance(content, tuple) else (content, 0o644)
            info = tarfile.TarInfo(path.lstrip("/"))
            info.size, info.mode = len(content), mode
            tar.addfile(info, io.BytesIO(content))
    archive = run("mktemp /tmp/rdma-peer-files-XXXXXX").strip()
    try:
        call("filesystem.file_receive", archive, base64.b64encode(buffer.getvalue()).decode(), {"mode": 0o600})
        run(f"tar -C {root} -xzf {archive}")
    finally:
        run(f"rm -f {archive}")


@contextlib.contextmanager
def guest_image(pool):
    """An Ubuntu cloud image in a zvol on ``pool``, prepared for ``rdma_peer_vm``. Yields its snapshot.

    cloud-init is disabled (there is no datasource), root accepts ``GUEST_KEY`` and the guest does not
    wait for a network at boot. ``rdma_peer_vm`` clones the snapshot.
    """
    zvol = f"{pool}/rdma-peer-image"
    snapshot = f"{zvol}@pristine"
    if call("pool.dataset.query", [["id", "=", zvol]]):
        # Left behind by an interrupted run, perhaps with guests cloned from it.
        clones = run(f"zfs list -H -o name,origin -t volume | awk -v s={snapshot} '$2 == s {{print $1}}'").split()
        for clone in clones:
            _delete_vms(disk=clone)
            _delete_dataset(clone)
        _delete_dataset(zvol)
    run(f"[ -f {GUEST_KEY} ] || ssh-keygen -q -t ed25519 -N '' -f {GUEST_KEY}")
    work = run(f"mktemp -d /mnt/{pool}/.rdma-peer-image-XXXXXX").strip()
    try:
        try:
            run(
                f"""\
                set -e
                wget -q -O {work}/image.qcow2 {IMAGE_URL}
                qemu-img convert -f qcow2 -O raw {work}/image.qcow2 {work}/image.raw
                """,
                timeout=600,
            )
            call("pool.dataset.create", {"name": zvol, "type": "VOLUME", "volsize": 4 * 1024**3, "sparse": True})
            run(f"dd if={work}/image.raw of=/dev/zvol/{zvol} bs=16M conv=sparse", timeout=600)
        finally:
            run(f"rm -rf {work}")
        with _mounted_root(zvol) as root:
            run(f"""\
                set -e
                touch {root}/etc/cloud/cloud-init.disabled
                ssh-keygen -A -f {root}
                mkdir -p -m 700 {root}/root/.ssh
                install -m 600 {GUEST_KEY}.pub {root}/root/.ssh/authorized_keys
                ln -sf /dev/null {root}/etc/systemd/system/systemd-networkd-wait-online.service
            """)
        call("pool.snapshot.create", {"dataset": zvol, "name": "pristine"})
        yield snapshot
    finally:
        call("pool.dataset.delete", zvol, {"recursive": True})


@dataclasses.dataclass(frozen=True)
class GuestNIC:
    """A guest virtio NIC on a TrueNAS bridge, renamed ``name`` in the guest.

    With ``addresses`` ('a.b.c.d/nn') systemd-networkd configures it; without, networkd leaves it
    alone for software in the guest to configure.
    """

    name: str
    bridge: str
    mac: str
    addresses: tuple = ()
    mtu: int = 1500

    def files(self):
        link = f"[Match]\nMACAddress={self.mac}\n\n[Link]\nName={self.name}\nMTUBytes={self.mtu}\n"
        network = f"[Match]\nMACAddress={self.mac}\n\n"
        if self.addresses:
            network += "[Network]\nLinkLocalAddressing=no\nIPv6AcceptRA=no\n"
            network += "".join(f"Address={address}\n" for address in self.addresses)
        else:
            network += "[Link]\nUnmanaged=yes\n"
        return {
            f"/etc/systemd/network/10-{self.name}.link": link.encode(),
            f"/etc/systemd/network/10-{self.name}.network": network.encode(),
        }


@dataclasses.dataclass
class RdmaPeerVM:
    vm: dict
    address: str

    def ssh(self, command, check=True, timeout=120):
        """Run ``command`` as root in the guest (through the TrueNAS under test)."""
        return ssh(f"{GUEST_SSH} root@{self.address} {shlex.quote(command)}", check=check, timeout=timeout)


@contextlib.contextmanager
def rdma_peer_vm(image, name, nics, files=None, memory=1024, boot_timeout=120):
    """Start a guest from ``image`` (see ``guest_image``) with ``nics`` (``GuestNIC``) and ``files``.

    It is reached over SSH at the first address of the first NIC. The pool dataset ``<pool>/<name>``
    holds its disk.
    """
    clone = f"{image.split('/')[0]}/{name}"
    address = str(ipaddress.ip_interface(nics[0].addresses[0]).ip)
    guest_files = {"/etc/hostname": f"{name}\n".encode(), **(files or {})}
    for nic in nics:
        guest_files.update(nic.files())

    _delete_vms(name=name, disk=clone)
    _delete_dataset(clone)
    call("pool.snapshot.clone", {"snapshot": image, "dataset_dst": clone})
    try:
        with _mounted_root(clone) as root:
            _put_files(root, guest_files)
        vm = call("vm.create", {"name": name, "memory": memory, "vcpus": 1, "autostart": False})
        try:
            for nic in nics:
                attributes = {"dtype": "NIC", "type": "VIRTIO", "nic_attach": nic.bridge, "mac": nic.mac}
                call("vm.device.create", {"vm": vm["id"], "attributes": attributes})
            disk = {"dtype": "DISK", "type": "VIRTIO", "path": f"/dev/zvol/{clone}"}
            call("vm.device.create", {"vm": vm["id"], "attributes": disk})
            call("vm.start", vm["id"])
            peer = RdmaPeerVM(vm, address)
            run(
                f"""\
                for i in $(seq {boot_timeout}); do
                    {GUEST_SSH} root@{address} true && exit 0
                    sleep 1
                done
                exit 1
                """,
                timeout=boot_timeout + 60,
            )
            yield peer
        finally:
            call("vm.delete", vm["id"], {"force": True})
    finally:
        call("pool.dataset.delete", clone)
