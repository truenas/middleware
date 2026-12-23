#!/usr/bin/env python3
"""Run the fake ES24N inside a VM, backed by the guest's real network and kernel NVMe-oF target.

The guest is the shelf. Each guest NIC on a data link is attached to one fabric port of the model
(``--attach IOM1:1=fabric0``). The model stays the source of truth, and this module keeps the guest
in step with it:

- the port's MAC address is the NIC's, so ``jbof.hardwire_node``'s ping and MAC check pass;
- a port is cabled while its NIC has carrier; unattached ports are unplugged;
- the IPv4 address and MTU that middleware POSTs to a port are applied to its NIC, while the port is
  enabled, statically configured and its IOM's fabric card is on;
- an rxe link sits on every attached NIC, and kernel ``nvmet`` exports one subsystem per powered drive
  on each configured port: NQN from ``Shelf.nqn``, serial from the drive (``map_es24n`` matches on
  it), namespace 1 backed by a small sparse file.

Run as root in the guest (standard library only)::

    python3 -m es24n.guest --iom1 192.0.2.11:443 --iom2 192.0.2.12:443 \\
        --attach IOM1:1=fabric0 --drives 4 \\
        [--number N] [--serial S] [--uuid U] [--control 127.0.0.1:8080] [--state-dir /var/lib/fake-es24n]
"""

import argparse
import contextlib
import ipaddress
import logging
import os
import shutil
import signal
import subprocess
import threading
import uuid

from .control import ControlServer
from .model import Shelf
from .server import FakeES24N, _address

logger = logging.getLogger(__name__)

NVMET = "/sys/kernel/config/nvmet"
NVME_PORT = "4420"
NAMESPACE_BYTES = 1024**3
# Namespace identifiers are derived from the drive's serial, within this namespace.
DRIVE_IDENTITY = uuid.uuid5(uuid.NAMESPACE_URL, "fake-es24n/drive")
POLL_SECONDS = 1.0


def _run(*args):
    result = subprocess.run(args, capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(f"{' '.join(args)}: {result.stderr.strip() or f'exit status {result.returncode}'}")


def _write(path, value):
    with open(path, "w") as f:
        f.write(f"{value}\n")


def _read(path, default=""):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return default


class GuestShelf:
    def __init__(self, shelf, attachments, state_dir):
        """``attachments`` maps (IOM name, port number) to a guest netdev."""
        self.shelf = shelf
        self.attachments = attachments
        self.state_dir = state_dir
        self.lock = threading.Lock()
        self.applied_addresses = {}  # netdev -> "a.b.c.d/nn" or None
        self.applied_nvmet = None
        self.stopped = threading.Event()
        self.thread = None

    # Lifecycle

    def start(self):
        os.makedirs(self.state_dir, exist_ok=True)
        _run("modprobe", "-a", "rdma_rxe", "nvmet", "nvmet_rdma")
        rdma_links = subprocess.run(["rdma", "link", "show"], capture_output=True, text=True).stdout
        with self.shelf.lock:
            self.shelf.set_cabled(False)
            for (iom, number), netdev in self.attachments.items():
                port = self._port(iom, number)
                port.mac = _read(f"/sys/class/net/{netdev}/address")
                _run("ip", "link", "set", netdev, "up")
                if f"netdev {netdev} " not in rdma_links + " ":
                    _run("rdma", "link", "add", f"rxe_{netdev}", "type", "rxe", "netdev", netdev)
        self._clear_nvmet()
        self.shelf.listeners.append(self.reconcile)
        self.reconcile(self.shelf)
        self.thread = threading.Thread(target=self._poll, name="fake-es24n-guest", daemon=True)
        self.thread.start()
        return self

    def stop(self):
        self.stopped.set()
        if self.thread:
            self.thread.join()
        with contextlib.suppress(ValueError):
            self.shelf.listeners.remove(self.reconcile)
        self._clear_nvmet()

    def _poll(self):
        last_error = None
        while not self.stopped.wait(POLL_SECONDS):
            try:
                self.reconcile(self.shelf)
                last_error = None
            except Exception as e:
                # What failed stays unapplied, so the next poll retries it. Log each new failure once.
                if repr(e) != last_error:
                    logger.error("guest: reconcile failed", exc_info=True)
                    last_error = repr(e)

    def _port(self, iom, number):
        for port in self.shelf.iom(iom).ports:
            if port.number == number:
                return port
        raise KeyError((iom, number))

    # Desired state, read from the model

    def _desired(self):
        with self.shelf.lock:
            addresses = {}
            for (iom_name, number), netdev in self.attachments.items():
                iom, port = self.shelf.iom(iom_name), self._port(iom_name, number)
                port.cabled = _read(f"/sys/class/net/{netdev}/carrier", "0") == "1"
                configured = iom.link_up(port) and not port.dhcp and port.address not in ("", "0.0.0.0")
                if configured:
                    prefix = ipaddress.IPv4Network(f"0.0.0.0/{port.netmask}").prefixlen
                    addresses[netdev] = (f"{port.address}/{prefix}", port.mtu)
                else:
                    addresses[netdev] = (None, port.mtu)
            subsystems = {
                self.shelf.nqn(slot.number): slot.drive.serial
                for slot in self.shelf.slots
                if slot.drive is not None and slot.drive.powered
            }
            traddrs = sorted(a.split("/")[0] for a, _ in addresses.values() if a)
        return addresses, (tuple(sorted(subsystems.items())), tuple(traddrs))

    # Applying it

    def reconcile(self, shelf=None):
        """Apply what changed since the last call. Raises if applying fails; the next call retries."""
        addresses, nvmet = self._desired()
        with self.lock:
            for netdev, (address, mtu) in addresses.items():
                if self.applied_addresses.get(netdev) != (address, mtu):
                    # Until this completes the NIC's state is unknown, so a failure is retried.
                    self.applied_addresses.pop(netdev, None)
                    _run("ip", "link", "set", netdev, "mtu", str(mtu))
                    _run("ip", "-4", "addr", "flush", "dev", netdev)
                    if address:
                        _run("ip", "addr", "add", address, "dev", netdev)
                    self.applied_addresses[netdev] = (address, mtu)
            if nvmet != self.applied_nvmet:
                # Likewise: a half-applied target is rebuilt from scratch next time.
                self.applied_nvmet = None
                self._apply_nvmet(dict(nvmet[0]), list(nvmet[1]))
                self.applied_nvmet = nvmet

    def _clear_nvmet(self):
        if not os.path.isdir(NVMET):
            return
        with os.scandir(f"{NVMET}/ports") as ports:
            for port in ports:
                with os.scandir(f"{port.path}/subsystems") as links:
                    for link in links:
                        os.unlink(link.path)
                os.rmdir(port.path)
        with os.scandir(f"{NVMET}/subsystems") as subsystems:
            for subsystem in subsystems:
                self._remove_subsystem(subsystem.path)

    def _remove_subsystem(self, subsystem):
        with os.scandir(f"{subsystem}/namespaces") as namespaces:
            for namespace in namespaces:
                _write(f"{namespace.path}/enable", 0)
                os.rmdir(namespace.path)
        os.rmdir(subsystem)

    def _apply_nvmet(self, subsystems, traddrs):
        # Ports first: a port's address can't change while subsystems are linked to it.
        self._clear_nvmet()
        for nqn, serial in subsystems.items():
            subsystem = f"{NVMET}/subsystems/{nqn}"
            os.mkdir(subsystem)
            _write(f"{subsystem}/attr_allow_any_host", 1)
            _write(f"{subsystem}/attr_serial", serial)
            backing = os.path.join(self.state_dir, f"{serial}.img")
            if not os.path.exists(backing):
                with open(backing, "wb") as f:
                    f.truncate(NAMESPACE_BYTES)
            os.mkdir(f"{subsystem}/namespaces/1")
            _write(f"{subsystem}/namespaces/1/device_path", backing)
            # A drive's identifiers belong to the drive, so they must survive the subsystems being
            # rebuilt (after a config reset, say). Left unset, the kernel makes up new ones, and the
            # host drops a namespace whose identifiers change when it reconnects.
            identity = str(uuid.uuid5(DRIVE_IDENTITY, serial))
            _write(f"{subsystem}/namespaces/1/device_uuid", identity)
            _write(f"{subsystem}/namespaces/1/device_nguid", identity)
            _write(f"{subsystem}/namespaces/1/enable", 1)
        for index, traddr in enumerate(traddrs, 1):
            port = f"{NVMET}/ports/{index}"
            os.mkdir(port)
            _write(f"{port}/addr_trtype", "rdma")
            _write(f"{port}/addr_adrfam", "ipv4")
            _write(f"{port}/addr_traddr", traddr)
            _write(f"{port}/addr_trsvcid", NVME_PORT)
            for nqn in subsystems:
                os.symlink(f"{NVMET}/subsystems/{nqn}", f"{port}/subsystems/{nqn}")


def _attachment(value):
    port, _, netdev = value.partition("=")
    iom, _, number = port.partition(":")
    return (iom, int(number)), netdev


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--iom1", type=_address, required=True, metavar="HOST:PORT")
    parser.add_argument("--iom2", type=_address, required=True, metavar="HOST:PORT")
    parser.add_argument("--attach", type=_attachment, action="append", required=True, metavar="IOMn:PORT=NETDEV")
    parser.add_argument("--number", type=int, help="shelf number; give each shelf VM a different one")
    parser.add_argument("--serial", help="chassis serial (default: derived from the number)")
    parser.add_argument("--uuid", help="service root UUID (default: derived from the number)")
    parser.add_argument("--password", help="Admin password (default: the model default)")
    parser.add_argument("--drives", type=int, default=0, help="populate slots 1..N")
    parser.add_argument(
        "--control",
        type=_address,
        default=("127.0.0.1", 8080),
        metavar="HOST:PORT",
        help="test control endpoint (see control.py; default: 127.0.0.1:8080)",
    )
    parser.add_argument("--state-dir", default="/var/lib/fake-es24n", help="namespace backing files")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    shelf = Shelf(
        number=args.number,
        serial=args.serial,
        uuid=args.uuid,
        drives=args.drives,
        mgmt_addresses=(args.iom1[0], args.iom2[0]),
    )
    if args.password:
        shelf.set_password(args.password)
    guest = GuestShelf(shelf, dict(args.attach), args.state_dir).start()
    stopped = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stopped.set())
    try:
        with FakeES24N(shelf, (args.iom1, args.iom2)) as fake, ControlServer(shelf, args.control) as control:
            print(f"fake ES24N {shelf.uuid} serving {', '.join(fake.urls)}, control {control.url}", flush=True)
            with contextlib.suppress(KeyboardInterrupt):
                stopped.wait()
    finally:
        guest.stop()
        shutil.rmtree(args.state_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
