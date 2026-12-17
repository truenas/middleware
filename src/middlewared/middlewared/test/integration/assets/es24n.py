"""Fake ES24N expansion shelves, each running ``fake_servers/es24n/guest.py`` in an RDMA peer VM.

Each shelf gets its own VM, with both IOM management addresses on one NIC on a shared management
bridge, and one data link per ``ShelfSpec.links`` entry: a bridge, an rxe link on the TrueNAS (see
``rdma_peer_vm.rdma_link``) and a guest NIC attached to that fabric port of the model.

Add the shelves with ``jbof.create``, after mocking ``jbof.licensed`` (and ``truenas.is_ix_hardware``
for ``enclosure2.query``). See ``tests/sharing_protocols/jbof/README.md``.
"""

import contextlib
import dataclasses
import json
import os
import secrets
import shlex
import uuid

from middlewared.test.integration.assets.rdma_peer_vm import (
    GuestNIC,
    RdmaPeerVM,
    bridge,
    rdma_link,
    rdma_peer_vm,
    run,
)

__all__ = ["ES24NShelf", "ShelfSpec", "es24n_shelves"]

FAKE_PACKAGE = os.path.join(os.path.dirname(__file__), "..", "fake_servers", "es24n")
MGMT_BRIDGE = "br240"
MGMT_HOST_ADDRESS = "192.0.2.1/24"
FIRST_DATA_BRIDGE = 241
# What jbof.hardwire_shelf configures (`static_mtu`).
MTU = 5000
USERNAME = "Admin"
NVMET = "/sys/kernel/config/nvmet"
# guest.py's control endpoint (fake_servers/es24n/control.py), on the guest's loopback.
CONTROL_URL = "http://127.0.0.1:8080"


@dataclasses.dataclass(frozen=True)
class ShelfSpec:
    drives: int = 4
    # Fabric ports cabled to this TrueNAS, as (IOM, port). A single node is wired to one port.
    links: tuple = (("IOM1", 1),)


@dataclasses.dataclass
class ES24NShelf:
    number: int
    vm: RdmaPeerVM
    mgmt_ip1: str
    mgmt_ip2: str
    username: str
    password: str
    serial: str
    uuid: str
    # One per data link: {"rdma", "netdev"} of the TrueNAS end and "guest_netdev".
    links: list

    def credentials(self):
        """The ``jbof.create`` fields that reach this shelf."""
        return {"mgmt_ip1": self.mgmt_ip1, "mgmt_username": self.username, "mgmt_password": self.password}

    def control(self, method, path, data=None):
        """Call the shelf's control endpoint (see ``fake_servers/es24n/control.py``).

        POSTs return the new shelf state; this object's identity and password follow it.
        """
        command = f"curl -sS -X {method} -w '\\n%{{http_code}}' {CONTROL_URL}{path}"
        if data is not None:
            command += f" -H 'Content-Type: application/json' -d {shlex.quote(json.dumps(data))}"
        body, status = self.vm.ssh(command).strip().rsplit("\n", 1)
        result = json.loads(body)
        assert status == "200", f"{method} {path}: {status} {result}"
        if method == "POST":
            self.serial, self.uuid, self.password = result["serial"], result["uuid"], result["password"]
        return result

    def state(self):
        return self.control("GET", "/state")

    def requests(self):
        """The Redfish requests the shelf served: {"requests": [...], "unhandled": [...]}."""
        return self.control("GET", "/requests")

    def reset(self):
        """A configuration reset: new UUID, default password, fabric ports unconfigured."""
        return self.control("POST", "/reset")

    def replace(self, **fields):
        """Another shelf in this one's place: new serial (so new NQNs) and UUID, same drives."""
        return self.control("POST", "/replace", fields)

    def nqn(self, slot):
        """The NVMe-oF subsystem NQN of ``slot`` (``Shelf.nqn``)."""
        return f"nqn.2015-11.com.ves:nvme.ves-vds2249r.{self.serial.lower()}.{slot:02d}"

    def exported(self):
        """What the guest's NVMe-oF target exports: ({NQN: serial}, [port addresses])."""
        script = f"""
import json, os
base = "{NVMET}"
subsystems = {{e.name: open(f"{{e.path}}/attr_serial").read().strip() for e in os.scandir(f"{{base}}/subsystems")}}
ports = [open(f"{{e.path}}/addr_traddr").read().strip() for e in os.scandir(f"{{base}}/ports")]
print(json.dumps([subsystems, sorted(ports)]))
"""
        subsystems, ports = json.loads(self.vm.ssh(f"python3 -c '{script}'"))
        return subsystems, ports

    def fabric_addresses(self):
        """IPv4 addresses on the guest's data NICs, {netdev: ['a.b.c.d/nn', ...]}."""
        result = {}
        for link in self.links:
            out = json.loads(self.vm.ssh(f"ip -j -4 addr show dev {link['guest_netdev']}"))
            result[link["guest_netdev"]] = [f"{a['local']}/{a['prefixlen']}" for i in out for a in i["addr_info"]]
        return result


def _package_files():
    files = {}
    for entry in sorted(os.scandir(FAKE_PACKAGE), key=lambda e: e.name):
        if entry.name.endswith(".py"):
            with open(entry.path, "rb") as f:
                files[f"/opt/fake-es24n/es24n/{entry.name}"] = f.read()
    return files


def _service(shelf, spec, attachments):
    args = [
        f"--iom1 {shelf.mgmt_ip1}:443",
        f"--iom2 {shelf.mgmt_ip2}:443",
        *(f"--attach {iom}:{port}={netdev}" for (iom, port), netdev in attachments),
        f"--drives {spec.drives}",
        f"--number {shelf.number}",
        f"--serial {shelf.serial}",
        f"--uuid {shelf.uuid}",
        f"--password {shelf.password}",
    ]
    return f"""[Unit]
Description=Fake ES24N shelf {shelf.number}
After=systemd-networkd.service

[Service]
Environment=PYTHONPATH=/opt/fake-es24n
ExecStart=/usr/bin/python3 -m es24n.guest {" ".join(args)}
Restart=on-failure

[Install]
WantedBy=multi-user.target
""".encode()


@contextlib.contextmanager
def es24n_shelves(image, specs=(ShelfSpec(),)):
    """Start one fake shelf per ``ShelfSpec``. ``image`` is from ``rdma_peer_vm.guest_image``.

    Yields a list of ``ES24NShelf``. Each shelf has its own serial and UUID, so a test can add all
    of them.
    """
    with contextlib.ExitStack() as stack:
        stack.enter_context(bridge(MGMT_BRIDGE, MGMT_HOST_ADDRESS, mtu=1500))
        package = _package_files()
        shelves = []
        link_index = 0
        for index, spec in enumerate(specs):
            number = index + 1
            shelf = ES24NShelf(
                number=number,
                vm=None,
                mgmt_ip1=f"192.0.2.{10 * number + 1}",
                mgmt_ip2=f"192.0.2.{10 * number + 2}",
                username=USERNAME,
                password=secrets.token_hex(8),
                serial=f"FAKE{secrets.randbelow(10**9):09d}A0A",
                uuid=str(uuid.uuid4()),
                links=[],
            )
            nics = [
                GuestNIC(
                    "mgmt0",
                    MGMT_BRIDGE,
                    f"02:09:3d:00:{number:02x}:ff",
                    addresses=(f"{shelf.mgmt_ip1}/24", f"{shelf.mgmt_ip2}/24"),
                )
            ]
            attachments = []
            for port_index, port in enumerate(spec.links):
                data_bridge = stack.enter_context(bridge(f"br{FIRST_DATA_BRIDGE + link_index}", mtu=MTU))
                host_end = stack.enter_context(rdma_link(link_index, data_bridge, mtu=MTU))
                guest_netdev = f"fabric{port_index}"
                nics.append(GuestNIC(guest_netdev, data_bridge, f"02:0c:ca:00:{number:02x}:{port_index:02x}", mtu=MTU))
                attachments.append((port, guest_netdev))
                shelf.links.append({**host_end, "guest_netdev": guest_netdev})
                link_index += 1
            files = {**package, "/etc/systemd/system/fake-es24n.service": _service(shelf, spec, attachments)}
            shelf.vm = stack.enter_context(rdma_peer_vm(image, f"es24n{number}", nics, files))
            shelf.vm.ssh("systemctl enable --now fake-es24n.service")
            run(f"""\
                for i in $(seq 60); do
                    curl -ksf -o /dev/null https://{shelf.mgmt_ip1}/redfish/v1 &&
                        curl -ksf -o /dev/null https://{shelf.mgmt_ip2}/redfish/v1 && exit 0
                    sleep 1
                done
                exit 1
            """)
            shelves.append(shelf)
        yield shelves
