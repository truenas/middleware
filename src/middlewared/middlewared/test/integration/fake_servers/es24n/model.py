"""Object model of a fake ES24N (Viking VDS2249R2) NVMe-oF expansion shelf.

The Redfish service in ``redfish.py`` renders its resources from this model on every request, so a
test changes the shelf by changing the model (for example ``shelf.insert_drive(3)`` or
``shelf.reset()``), never by editing JSON.

Only what middleware reads or writes is modelled. Field names, ``@odata`` ids and fixed strings
follow a recording of a real shelf. Identity values (serial numbers, MAC and IP
addresses, the service UUID) are made up unless a test passes its own.

Behaviour the recording could not show (it was taken with every slot empty, and only with GETs) is
marked "not verified" where it is implemented.

Standard library only: the same code runs in unit tests, on a TrueNAS host and inside a VM.
"""

import dataclasses
import itertools
import logging
import threading

SLOT_COUNT = 24
FAN_COUNT = 6
IOM_NAMES = ("IOM1", "IOM2")
FABRIC_PORTS_PER_IOM = 2

DEFAULT_USERNAME = "Admin"
DEFAULT_PASSWORD = "fake-es24n-password"
SESSION_TIMEOUT = 1800

PRODUCT = "ves-vds2249r-RFlex"
CHASSIS_MODEL = "VDS2249R2-CH-01"
MANUFACTURER = "Viking Enterprise Solutions"

logger = logging.getLogger(__name__)

_shelf_numbers = itertools.count(1)
_numbers_in_use = set()


def _shelf_number(number=None):
    """``number``, or the lowest number this process has not used yet."""
    if number is None:
        number = next(n for n in _shelf_numbers if n not in _numbers_in_use)
    _numbers_in_use.add(number)
    return number


def _mac(prefix, *parts):
    return ":".join([prefix] + [f"{p:02x}" for p in parts])


@dataclasses.dataclass
class Drive:
    serial: str
    model: str = "FAKE NVMe SSD"
    capacity_bytes: int = 3_840_755_982_336
    temperature: float = 30.0
    powered: bool = True

    @property
    def state(self):
        # Not verified: what a real shelf reports for a powered-off (Drive.Reset ForceOff) drive.
        return "Enabled" if self.powered else "Disabled"


@dataclasses.dataclass
class Slot:
    number: int
    drive: Drive | None = None
    identify: bool = False


@dataclasses.dataclass
class MgmtInterface:
    """The IOM's management (BMC) port, ``/Managers/<IOM>/EthernetInterfaces/1``."""

    mac: str
    address: str
    netmask: str = "255.255.255.0"
    gateway: str = "0.0.0.0"
    dhcp: bool = False
    hostname: str = ""
    fqdn: str = ""
    nameservers: list[str] = dataclasses.field(default_factory=lambda: ["127.0.0.1"])
    ipv6_static: list[dict] = dataclasses.field(default_factory=list)


@dataclasses.dataclass
class FabricPort:
    """One NVMe-oF data port, ``/Chassis/<IOM>/NetworkAdapters/1/NetworkDeviceFunctions/Ethernet<n>``.

    The defaults are what middleware's ``unwire_shelf`` leaves (DHCP, no address, MTU 1500). Not
    verified: the state of a shelf straight from the factory.
    """

    number: int
    mac: str
    address: str = "0.0.0.0"
    netmask: str = "255.255.255.0"
    gateway: str = "0.0.0.0"
    dhcp: bool = True
    mtu: int = 1500
    enabled: bool = True
    cabled: bool = True

    def unconfigure(self):
        self.address, self.netmask, self.gateway = "0.0.0.0", "255.255.255.0", "0.0.0.0"
        self.dhcp, self.mtu, self.enabled = True, 1500, True


@dataclasses.dataclass
class Iom:
    name: str
    mgmt: MgmtInterface
    ports: list[FabricPort]
    fabric_card_on: bool = True
    fabric_card_resets: list[str] = dataclasses.field(default_factory=list)

    def link_up(self, port):
        return self.fabric_card_on and port.enabled and port.cabled


@dataclasses.dataclass
class PowerSupply:
    id: str
    serial: str
    model: str = "YSEF1600EM-2A01P10"
    manufacturer: str = "3Y POWER"
    firmware: str = "A02"
    capacity_watts: int = 1600
    health: str = "OK"
    state: str = "Enabled"
    line_input: str = "Normal"
    input_voltage: float = 213.0
    fan_rpm: float = 8848.0
    temperature: float = 27.0


@dataclasses.dataclass
class Fan:
    id: str
    rpm: float = 9888.0
    health: str = "OK"
    state: str = "Enabled"
    identify: bool = False


@dataclasses.dataclass
class Session:
    id: str
    token: str
    username: str
    iom: str
    expires: float


class Shelf:
    """A whole shelf: identity, credentials, both IOMs, 24 slots, power and cooling.

    The HTTP server is threaded, so code that changes the shelf while it is being served should
    hold ``shelf.lock`` (the model methods below do).
    """

    def __init__(
        self,
        *,
        number=None,
        serial=None,
        uuid=None,
        username=DEFAULT_USERNAME,
        password=DEFAULT_PASSWORD,
        mgmt_addresses=("192.0.2.11", "192.0.2.12"),
        drives=0,
    ):
        self.lock = threading.RLock()
        # Distinguishes the shelf's drive serials and MACs. Shelves in separate processes (one per
        # VM) must be given different numbers.
        self.number = _shelf_number(number)
        # Counts identity changes (reset, replace), so each new identity is unique to this shelf.
        self.generation = 0
        self.serial = serial or self._new_serial()
        self.uuid = uuid or self._new_uuid()
        self.username = username
        self.password = password
        self.session_timeout = SESSION_TIMEOUT
        self.sessions: dict[str, Session] = {}
        self.identify = False
        self.ioms = [self._new_iom(index, address) for index, address in enumerate(mgmt_addresses)]
        self.slots = [Slot(number) for number in range(1, SLOT_COUNT + 1)]
        self.power_supplies = [
            PowerSupply("PSU1", f"FAKEPSU{self.number:05d}1", input_voltage=213.0, fan_rpm=8848.0),
            PowerSupply("PSU2", f"FAKEPSU{self.number:05d}2", input_voltage=212.0, fan_rpm=8829.0),
        ]
        self.fans = [Fan(f"Fan{n}") for n in range(1, FAN_COUNT + 1)]
        self.midplane_temperatures = [25.0, 25.0]
        # Every request served, as (iom, method, target, status). Tests read this to see what
        # middleware asked for.
        self.requests: list[tuple[str, str, str, int]] = []
        # Requests for something the model does not have (404s, unsupported $expand or properties),
        # as (iom, method, target, reason). A non-empty list usually means middleware started using
        # a resource the fake lacks.
        self.unhandled: list[tuple[str, str, str, str]] = []
        # Called with the shelf after a request changed it. In a VM, `guest.py` uses this to apply
        # the change to the guest's network and NVMe-oF target. See `notify` for errors.
        self.listeners: list = []
        for number in range(1, drives + 1):
            self.insert_drive(number)

    # Identity

    # Made from the shelf number and generation, so shelves in separate processes (one per VM) differ
    # as long as their numbers do.

    def _new_serial(self):
        # Same length and shape as a real chassis serial (16 characters).
        return f"FAKE{self.number:05d}{self.generation:04d}A0A"

    def _new_uuid(self):
        return f"00000000-0000-4000-8000-{self.number:06x}{self.generation:06x}"

    def _new_iom(self, index, address):
        name = IOM_NAMES[index]
        mgmt = MgmtInterface(
            mac=_mac("02:09:3d", self.number, index, 0xFF),
            address=address,
            hostname=self.mgmt_hostname(index),
        )
        ports = [
            FabricPort(number, _mac("02:0c:ca", self.number, index, number))
            for number in range(1, FABRIC_PORTS_PER_IOM + 1)
        ]
        return Iom(name, mgmt, ports)

    def mgmt_hostname(self, iom_index):
        return f"ves-ves-vds2249r-{self.serial}-mgr{iom_index + 1}"

    def nqn(self, slot_number):
        """The NVMe-oF subsystem NQN of a slot. It embeds the chassis serial, so it changes with the shelf."""
        return f"nqn.2015-11.com.ves:nvme.ves-vds2249r.{self.serial.lower()}.{slot_number:02d}"

    def iom(self, name):
        for iom in self.ioms:
            if iom.name == name:
                return iom
        raise KeyError(name)

    def slot(self, number):
        return self.slots[number - 1]

    # Drives

    def insert_drive(self, slot_number, serial=None, **kwargs):
        with self.lock:
            drive = Drive(serial or f"FAKEDRV{self.number:04d}{slot_number:02d}", **kwargs)
            self.slot(slot_number).drive = drive
            return drive

    def remove_drive(self, slot_number):
        with self.lock:
            self.slot(slot_number).drive = None

    # Credentials and sessions

    def set_password(self, password):
        with self.lock:
            self.password = password

    def notify(self):
        """Tell the listeners that the shelf changed. Returns the errors they raised, after logging them."""
        errors = []
        for listener in list(self.listeners):
            try:
                listener(self)
            except Exception as e:
                logger.error("fake ES24N %s: applying a change failed", self.serial, exc_info=True)
                errors.append(f"{type(e).__name__}: {e}")
        return errors

    def expire_sessions(self):
        """Forget every session, as a reboot of both IOMs would."""
        with self.lock:
            self.sessions.clear()

    # Whole-shelf events (NAS-145398)

    def reset(self):
        """A configuration reset: a new service UUID, the default password, fabric ports unconfigured.

        Sessions end. The serial number, and so the drive NQNs, stay the same.
        """
        with self.lock:
            self.generation += 1
            self.uuid = self._new_uuid()
            self.password = DEFAULT_PASSWORD
            self.sessions.clear()
            for iom in self.ioms:
                for port in iom.ports:
                    port.unconfigure()

    def replace(self, *, serial=None, uuid=None, password=None):
        """Swap in another shelf set up with the same management addresses.

        It has a new serial number (so new drive NQNs) and service UUID, and unconfigured fabric
        ports. The drives stay in their slots, as if they had been moved across.
        """
        with self.lock:
            self.generation += 1
            self.serial = serial or self._new_serial()
            self.uuid = uuid or self._new_uuid()
            if password is not None:
                self.password = password
            self.sessions.clear()
            for index, iom in enumerate(self.ioms):
                iom.mgmt.hostname = self.mgmt_hostname(index)
                for port in iom.ports:
                    port.unconfigure()

    # Fabric

    def set_cabled(self, cabled, iom=None, port=None):
        """Plug or unplug data cables: every port, or one IOM's ports, or one port."""
        with self.lock:
            for i in self.ioms:
                if iom is not None and i.name != iom:
                    continue
                for p in i.ports:
                    if port is None or p.number == port:
                        p.cabled = cabled
