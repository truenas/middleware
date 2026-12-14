"""Redfish resources of the fake ES24N, rendered from the model, and request handling.

``RedfishService.handle()`` takes a request and returns a ``Response``; it does no networking, so
tests can call it directly. ``server.py`` puts it behind HTTPS.

What the recording of a real shelf showed, and this reproduces:

- ``GET /redfish/v1`` needs no authentication; everything else takes HTTP Basic or a session token
  (``X-Auth-Token``) and otherwise answers 401 with ``WWW-Authenticate: Basic`` and an HTML body;
- each IOM lists itself first in ``Chassis`` and ``Managers``;
- logging in answers 201 with ``X-Auth-Token``, ``Location`` and a non-standard ``Report-Slot``
  header and no ``Content-Type``; logging out answers 200 with ``{"ok": {"code": "200"}}``;
- ``$expand`` of a subsystem with ``$levels=2`` expands the collection to just its ``Members``.

Not verified (the recording has GETs only): how a real shelf answers writes and actions. Here they
answer 200 with the changed resource, or ``{}`` for an action, and 400 for anything unexpected.
"""

import base64
import binascii
import dataclasses
import json
import re
import secrets
import time
import urllib.parse

from .model import CHASSIS_MODEL, IOM_NAMES, MANUFACTURER, PRODUCT, Session

ROOT = "/redfish/v1"
CHASSIS = f"{ROOT}/Chassis/2U24"
SESSIONS = f"{ROOT}/SessionService/Sessions"

COMMON_HEADERS = {
    "Connection": "close",
    "Access-Control-Allow-Methods": "GET, POST, PATCH, DELETE",
    "Access-Control-Expose-Headers": "X-Auth-Token",
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Headers": "Content-Type, Authorization, X-Auth-Token",
}
UNAUTHORIZED_BODY = b"<html><body>Invalid Login</body></html>"

EXPAND_MEMBERS = (".", "*")
EXPAND_TWO_LEVELS = "*($levels=2)"


@dataclasses.dataclass
class Response:
    status: int
    headers: dict[str, str]
    body: bytes

    def json(self):
        return json.loads(self.body)


class RedfishError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def ref(uri):
    return {"@odata.id": uri}


def collection(uri, odata_type, name, members, **extra):
    return {
        "@odata.id": uri,
        "@odata.type": odata_type,
        **extra,
        "Members": members,
        "Members@odata.count": len(members),
        "Name": name,
    }


def _status(state, health="OK"):
    return {"Health": health, "State": state} if health else {"State": state}


class RedfishService:
    def __init__(self, shelf):
        self.shelf = shelf
        self.routes = [
            (r"", {"GET": self.get_root}),
            (r"/SessionService/Sessions", {"GET": self.get_sessions, "POST": self.login}),
            (r"/SessionService/Sessions/(?P<session_id>[^/]+)", {"GET": self.get_session, "DELETE": self.logout}),
            (r"/Chassis", {"GET": self.get_chassis_collection}),
            (r"/Chassis/2U24", {"GET": self.get_chassis}),
            (r"/Chassis/2U24/Drives", {"GET": self.get_drives}),
            (
                r"/Chassis/2U24/Drives/(?P<slot>\d+)",
                {"GET": self.get_drive, "POST": self.set_drive, "PATCH": self.set_drive},
            ),
            (r"/Chassis/2U24/Drives/(?P<slot>\d+)/Actions/Drive\.Reset", {"POST": self.reset_drive}),
            (r"/Chassis/2U24/PowerSubsystem", {"GET": self.get_power_subsystem}),
            (r"/Chassis/2U24/PowerSubsystem/PowerSupplies", {"GET": self.get_power_supplies}),
            (r"/Chassis/2U24/PowerSubsystem/PowerSupplies/(?P<psu>[^/]+)", {"GET": self.get_power_supply}),
            (r"/Chassis/2U24/ThermalSubsystem", {"GET": self.get_thermal_subsystem}),
            (r"/Chassis/2U24/ThermalSubsystem/Fans", {"GET": self.get_fans}),
            (r"/Chassis/2U24/ThermalSubsystem/Fans/(?P<fan>[^/]+)", {"GET": self.get_fan}),
            (r"/Chassis/2U24/Sensors", {"GET": self.get_sensors}),
            (r"/Chassis/2U24/Sensors/(?P<sensor>[^/]+)", {"GET": self.get_sensor}),
            (r"/Managers", {"GET": self.get_managers}),
            (r"/Managers/(?P<target>IOM[12])/EthernetInterfaces", {"GET": self.get_mgmt_interfaces}),
            (
                r"/Managers/(?P<target>IOM[12])/EthernetInterfaces/1",
                {"GET": self.get_mgmt_interface, "POST": self.set_mgmt_interface, "PATCH": self.set_mgmt_interface},
            ),
            (
                r"/Chassis/(?P<target>IOM[12])/NetworkAdapters/1/NetworkDeviceFunctions",
                {"GET": self.get_network_device_functions},
            ),
            (
                r"/Chassis/(?P<target>IOM[12])/NetworkAdapters/1/NetworkDeviceFunctions/Ethernet(?P<port>\d+)"
                r"/EthernetInterfaces/1",
                {
                    "GET": self.get_fabric_interface,
                    "POST": self.set_fabric_interface,
                    "PATCH": self.set_fabric_interface,
                },
            ),
            (
                r"/Chassis/(?P<target>IOM[12])/NetworkAdapters/1/Actions/Oem/VikingEnterpriseSolutions\.Reset",
                {"POST": self.reset_fabric_card},
            ),
        ]
        self.routes = [(re.compile(re.escape(ROOT) + pattern), methods) for pattern, methods in self.routes]

    # Request handling

    def handle(self, iom, method, target, headers=None, body=b""):
        """Serve one request arriving at IOM ``iom`` ('IOM1' or 'IOM2')."""
        headers = {k.lower(): v for k, v in (headers or {}).items()}
        split = urllib.parse.urlsplit(target)
        path = urllib.parse.unquote(split.path).rstrip("/") or "/"
        query = dict(urllib.parse.parse_qsl(split.query, keep_blank_values=True))
        with self.shelf.lock:
            try:
                response = self._dispatch(iom, method, target, path, query, headers, body)
            except RedfishError as e:
                if e.status in (400, 404, 405):
                    self.shelf.unhandled.append((iom, method, target, e.message))
                response = self._error(e.status, e.message)
            self.shelf.requests.append((iom, method, target, response.status))
        if method in ("POST", "PATCH", "DELETE") and response.status < 400:
            # A real shelf would have answered; a listener's failure is the fake's problem (logged).
            self.shelf.notify()
        return response

    def _dispatch(self, iom, method, target, path, query, headers, body):
        is_login = path == SESSIONS and method == "POST"
        if path != ROOT and not is_login and not self._authenticated(headers):
            return Response(401, {"WWW-Authenticate": 'Basic realm="Redfish User"'}, UNAUTHORIZED_BODY)

        for pattern, methods in self.routes:
            if match := pattern.fullmatch(path):
                break
        else:
            raise RedfishError(404, f"{path}: no such resource")
        if method not in methods:
            raise RedfishError(405, f"{method} {path}: method not allowed")

        data = None
        if method in ("POST", "PATCH"):
            try:
                data = json.loads(body or b"{}")
            except ValueError:
                raise RedfishError(400, f"{method} {path}: body is not JSON")
            if not isinstance(data, dict):
                raise RedfishError(400, f"{method} {path}: body is not a JSON object")

        handler = methods[method]
        kwargs = match.groupdict()
        if method in ("POST", "PATCH"):
            kwargs["data"] = data
        if method == "GET":
            kwargs["expand"] = query.get("$expand")
        result = handler(iom, **kwargs)
        if isinstance(result, Response):
            return result
        return self._json(200, result)

    def _json(self, status, data, headers=None):
        return Response(
            status, {**COMMON_HEADERS, "Content-Type": "application/json", **(headers or {})}, json.dumps(data).encode()
        )

    def _error(self, status, message):
        return self._json(status, {"error": {"code": "Base.1.0.GeneralError", "message": message}})

    def _authenticated(self, headers):
        shelf = self.shelf
        if token := headers.get("x-auth-token"):
            for session in list(shelf.sessions.values()):
                if session.expires < time.monotonic():
                    del shelf.sessions[session.id]
                elif secrets.compare_digest(session.token, token):
                    session.expires = time.monotonic() + shelf.session_timeout
                    return True
            return False
        scheme, _, credentials = headers.get("authorization", "").partition(" ")
        if scheme.lower() != "basic":
            return False
        try:
            username, _, password = base64.b64decode(credentials, validate=True).decode().partition(":")
        except (binascii.Error, UnicodeDecodeError):
            return False
        return username == shelf.username and secrets.compare_digest(password, shelf.password)

    def _unsupported_expand(self, uri, expand):
        if expand is not None:
            raise RedfishError(400, f"{uri}: $expand={expand} is not modelled")

    def _check_keys(self, uri, data, allowed):
        if unknown := set(data) - set(allowed):
            raise RedfishError(400, f"{uri}: unsupported properties {sorted(unknown)}")

    # Service root and sessions

    def get_root(self, iom, expand=None):
        self._unsupported_expand(ROOT, expand)
        return {
            "@odata.id": ROOT,
            "@odata.type": "#ServiceRoot.v1_16_0.ServiceRoot",
            "AccountService": ref(f"{ROOT}/AccountService"),
            "Chassis": ref(f"{ROOT}/Chassis"),
            "Fabrics": ref(f"{ROOT}/Fabrics"),
            "Id": "RootService",
            "Links": {"Sessions": ref(SESSIONS)},
            "Managers": ref(f"{ROOT}/Managers"),
            "Name": "Root Service",
            "Product": PRODUCT,
            "RedfishVersion": "1.16.0",
            "SessionService": ref(f"{ROOT}/SessionService"),
            "Storage": ref(f"{ROOT}/Storage"),
            "Tasks": ref(f"{ROOT}/TaskService"),
            "UUID": self.shelf.uuid,
            "UpdateService": ref(f"{ROOT}/UpdateService"),
        }

    def _session(self, session):
        return {
            "@odata.context": "/redfish/v1/$metadata#Session.Session",
            "@odata.id": f"{SESSIONS}/{session.id}",
            "@odata.type": "#Session.v1_6_0.Session",
            "Description": "Manager User Session",
            "Id": session.id,
            "Name": "User Session",
            "UserName": session.username,
        }

    def get_sessions(self, iom, expand=None):
        self._unsupported_expand(SESSIONS, expand)
        return {
            "@odata.context": "/redfish/v1/$metadata#SessionCollection.SessionCollection",
            **collection(
                SESSIONS,
                "#SessionCollection.SessionCollection",
                "Session Collection",
                [ref(f"{SESSIONS}/{s}") for s in self.shelf.sessions],
            ),
        }

    def get_session(self, iom, session_id, expand=None):
        self._unsupported_expand(SESSIONS, expand)
        try:
            return self._session(self.shelf.sessions[session_id])
        except KeyError:
            raise RedfishError(404, f"{SESSIONS}/{session_id}: no such session")

    def login(self, iom, data):
        shelf = self.shelf
        username, password = data.get("UserName"), data.get("Password")
        if (
            username != shelf.username
            or not isinstance(password, str)
            or not secrets.compare_digest(password, shelf.password)
        ):
            # Not verified: the status and body a real shelf sends for a failed login.
            return Response(401, {"WWW-Authenticate": 'Basic realm="Redfish User"'}, UNAUTHORIZED_BODY)
        session_id = secrets.token_hex(4)
        token = secrets.token_hex(16)
        session = shelf.sessions[session_id] = Session(
            session_id, token, username, iom, time.monotonic() + shelf.session_timeout
        )
        location = f"{SESSIONS}/{session_id}"
        return Response(
            201,
            {"X-Auth-Token": token, "Location": location, "Report-Slot": iom},
            json.dumps(self._session(session)).encode(),
        )

    def logout(self, iom, session_id):
        if self.shelf.sessions.pop(session_id, None) is None:
            raise RedfishError(404, f"{SESSIONS}/{session_id}: no such session")
        return {"ok": {"code": "200"}}

    # Chassis and drives

    def _iom_order(self, iom):
        """Each IOM lists itself first."""
        return [iom] + [name for name in IOM_NAMES if name != iom]

    def get_chassis_collection(self, iom, expand=None):
        self._unsupported_expand(f"{ROOT}/Chassis", expand)
        members = [ref(CHASSIS)] + [ref(f"{ROOT}/Chassis/{name}") for name in self._iom_order(iom)]
        return collection(f"{ROOT}/Chassis", "#ChassisCollection.ChassisCollection", "Chassis Collection", members)

    def get_chassis(self, iom, expand=None):
        self._unsupported_expand(CHASSIS, expand)
        return {
            "@odata.id": CHASSIS,
            "@odata.type": "#Chassis.v1_25_0.Chassis",
            "Assembly": ref(f"{CHASSIS}/Assembly"),
            "ChassisType": "RackMount",
            "Drives": ref(f"{CHASSIS}/Drives"),
            "Id": "2U24",
            "LocationIndicatorActive": self.shelf.identify,
            "Manufacturer": MANUFACTURER,
            "Model": CHASSIS_MODEL,
            "Name": "NVMe-oF JBOF Enclosure",
            "PartNumber": CHASSIS_MODEL,
            "PowerSubsystem": ref(f"{CHASSIS}/PowerSubsystem"),
            "Sensors": ref(f"{CHASSIS}/Sensors"),
            "SerialNumber": self.shelf.serial,
            "ThermalSubsystem": ref(f"{CHASSIS}/ThermalSubsystem"),
        }

    def _slot(self, number):
        number = int(number)
        if not 1 <= number <= len(self.shelf.slots):
            raise RedfishError(404, f"{CHASSIS}/Drives/{number}: no such slot")
        return self.shelf.slot(number)

    def _drive(self, slot):
        uri = f"{CHASSIS}/Drives/{slot.number}"
        drive = slot.drive
        resource = {
            "@odata.id": uri,
            "@odata.type": "#Drive.v1_17_0.Drive",
            "Actions": {
                "#Drive.Reset": {
                    "ResetType@Redfish.AllowableValues": ["On", "ForceOff"],
                    "target": f"{uri}/Actions/Drive.Reset",
                },
            },
            "CapacityBytes": drive.capacity_bytes if drive else 0,
            "Id": str(slot.number),
            "Links": {"Endpoints": [ref(f"{ROOT}/Fabrics/NVMeoF/Endpoints/{self.shelf.nqn(slot.number)}")]},
            "LocationIndicatorActive": slot.identify,
            "MediaType": "SSD",
            "Name": f"Slot{slot.number:02d}",
            "NegotiatedSpeedGbs": 0,
            "Protocol": "NVMeOverFabrics",
            "Status": {"Health": "OK", "HealthRollup": "OK", "State": drive.state if drive else "Absent"},
        }
        if drive:
            # Not verified: the recording has no populated slot, so these property names for a present
            # drive are the standard Drive ones, not seen on a real shelf.
            resource["Model"] = drive.model
            resource["SerialNumber"] = drive.serial
        return resource

    def get_drives(self, iom, expand=None):
        uri = f"{CHASSIS}/Drives"
        if expand in EXPAND_MEMBERS:
            members = [self._drive(slot) for slot in self.shelf.slots]
        else:
            self._unsupported_expand(uri, expand)
            members = [ref(f"{uri}/{slot.number}") for slot in self.shelf.slots]
        return collection(uri, "#DriveCollection.DriveCollection", "Drive Collection", members)

    def get_drive(self, iom, slot, expand=None):
        self._unsupported_expand(f"{CHASSIS}/Drives/{slot}", expand)
        return self._drive(self._slot(slot))

    def set_drive(self, iom, slot, data):
        slot = self._slot(slot)
        self._check_keys(f"{CHASSIS}/Drives/{slot.number}", data, ["LocationIndicatorActive"])
        if "LocationIndicatorActive" in data:
            if not isinstance(data["LocationIndicatorActive"], bool):
                raise RedfishError(400, "LocationIndicatorActive must be a boolean")
            slot.identify = data["LocationIndicatorActive"]
        return self._drive(slot)

    def reset_drive(self, iom, slot, data):
        slot = self._slot(slot)
        uri = f"{CHASSIS}/Drives/{slot.number}/Actions/Drive.Reset"
        self._check_keys(uri, data, ["ResetType"])
        reset_type = data.get("ResetType")
        if reset_type not in ("On", "ForceOff"):
            raise RedfishError(400, f"{uri}: ResetType {reset_type!r} is not allowed")
        if slot.drive is None:
            # Not verified: how a real shelf answers a reset of an empty slot.
            raise RedfishError(400, f"{uri}: slot is empty")
        slot.drive.powered = reset_type == "On"
        return {}

    # Power, cooling and sensors

    def _power_supply(self, psu):
        uri = f"{CHASSIS}/PowerSubsystem/PowerSupplies/{psu.id}"
        return {
            "@odata.id": uri,
            "@odata.type": "#PowerSupply.v1_5_1.PowerSupply",
            "Actions": {
                "#PowerSupply.Reset": {
                    "ResetType@Redfish.AllowableValues": ["On", "ForceOff"],
                    "target": f"{uri}/Actions/PowerSupply.Reset",
                },
            },
            "FirmwareVersion": psu.firmware,
            "Id": psu.id,
            "LineInputStatus": psu.line_input,
            "Manufacturer": psu.manufacturer,
            "Model": psu.model,
            "Name": psu.id,
            "PowerCapacityWatts": psu.capacity_watts,
            "SerialNumber": psu.serial,
            "Status": _status(psu.state, psu.health),
        }

    def get_power_subsystem(self, iom, expand=None):
        uri = f"{CHASSIS}/PowerSubsystem"
        if expand == EXPAND_TWO_LEVELS:
            supplies = {"Members": [self._power_supply(psu) for psu in self.shelf.power_supplies]}
        else:
            self._unsupported_expand(uri, expand)
            supplies = ref(f"{uri}/PowerSupplies")
        return {
            "@odata.id": uri,
            "@odata.type": "#PowerSubsystem.v1_1_0.PowerSubsystem",
            "Id": "PowerSubsystem",
            "Name": "Power Subsystem for Chassis",
            "PowerSupplies": supplies,
        }

    def get_power_supplies(self, iom, expand=None):
        uri = f"{CHASSIS}/PowerSubsystem/PowerSupplies"
        self._unsupported_expand(uri, expand)
        return collection(
            uri,
            "#PowerSupplyCollection.PowerSupplyCollection",
            "PowerSupply Collection",
            [ref(f"{uri}/{psu.id}") for psu in self.shelf.power_supplies],
            Description="A Collection of System PowerSupplies",
        )

    def get_power_supply(self, iom, psu, expand=None):
        for p in self.shelf.power_supplies:
            if p.id == psu:
                self._unsupported_expand(f"{CHASSIS}/PowerSubsystem/PowerSupplies/{psu}", expand)
                return self._power_supply(p)
        raise RedfishError(404, f"{CHASSIS}/PowerSubsystem/PowerSupplies/{psu}: no such power supply")

    def _fan(self, fan):
        return {
            "@odata.id": f"{CHASSIS}/ThermalSubsystem/Fans/{fan.id}",
            "@odata.type": "#Fan.v1_4_0.Fan",
            "Id": fan.id,
            "LocationIndicatorActive": fan.identify,
            "Name": fan.id,
            "SpeedPercent": {"DataSourceUri": f"{CHASSIS}/Sensors/{fan.id}", "SpeedRPM": fan.rpm},
            "Status": _status(fan.state, fan.health),
        }

    def get_thermal_subsystem(self, iom, expand=None):
        uri = f"{CHASSIS}/ThermalSubsystem"
        if expand == EXPAND_TWO_LEVELS:
            fans = {"Members": [self._fan(fan) for fan in self.shelf.fans]}
        else:
            self._unsupported_expand(uri, expand)
            fans = ref(f"{uri}/Fans")
        return {
            "@odata.id": uri,
            "@odata.type": "#ThermalSubsystem.v1_2_0.ThermalSubsystem",
            "Fans": fans,
            "Id": "ThermalSubsystem",
            "Name": "Thermal Subsystem for Chassis",
        }

    def get_fans(self, iom, expand=None):
        uri = f"{CHASSIS}/ThermalSubsystem/Fans"
        self._unsupported_expand(uri, expand)
        return collection(
            uri, "#FanCollection.FanCollection", "Fan Collection", [ref(f"{uri}/{fan.id}") for fan in self.shelf.fans]
        )

    def get_fan(self, iom, fan, expand=None):
        for f in self.shelf.fans:
            if f.id == fan:
                self._unsupported_expand(f"{CHASSIS}/ThermalSubsystem/Fans/{fan}", expand)
                return self._fan(f)
        raise RedfishError(404, f"{CHASSIS}/ThermalSubsystem/Fans/{fan}: no such fan")

    def _sensors(self):
        """Every chassis sensor, in the order the shelf lists them."""
        shelf = self.shelf

        def sensor(id_, name, reading_type, units, reading, state="Enabled", health="OK", **extra):
            resource = {
                "@odata.id": f"{CHASSIS}/Sensors/{id_}",
                "@odata.type": "#Sensor.v1_6_0.Sensor",
                "Id": id_,
                "Name": name,
                **extra,
            }
            if reading is not None:
                resource["Reading"] = reading
            resource["ReadingType"] = reading_type
            if units:
                resource["ReadingUnits"] = units
            resource["Status"] = _status(state, health)
            return resource

        sensors = [sensor(fan.id, fan.id, "Rotational", "RPM", fan.rpm, PhysicalContext="Fan") for fan in shelf.fans]
        for n, psu in enumerate(shelf.power_supplies, 1):
            sensors.append(
                sensor(f"Fan{psu.id}", f"Fan{psu.id}", "Rotational", "RPM", psu.fan_rpm, PhysicalContext="Fan")
            )
        for n, psu in enumerate(shelf.power_supplies, 1):
            sensors.append(sensor(f"Temp{psu.id}Temp1", f"Temp{psu.id}Temp1", "Temperature", "C", psu.temperature))
        for n, psu in enumerate(shelf.power_supplies, 1):
            sensors.append(sensor(f"VoltPS{n}Vin", f"VoltPS{n}Vin", "Voltage", None, psu.input_voltage))
        for slot in shelf.slots:
            name = f"Temperature Sensor Drive {slot.number}"
            if slot.drive and slot.drive.powered:
                # Not verified: the recording has no populated slot.
                sensors.append(sensor(f"TempDrive{slot.number}", name, "Temperature", "C", slot.drive.temperature))
            else:
                sensors.append(
                    sensor(f"TempDrive{slot.number}", name, "Temperature", "C", None, state="Absent", health=None)
                )
        for n, temperature in enumerate(shelf.midplane_temperatures, 1):
            sensors.append(
                sensor(
                    f"TempSensMidplane{n}",
                    f"Midplane Temp{n}",
                    "Temperature",
                    "C",
                    temperature,
                    Thresholds={"UpperCaution": {"Reading": 50.0}, "UpperCritical": {"Reading": 55.0}},
                )
            )
        return sensors

    def get_sensors(self, iom, expand=None):
        uri = f"{CHASSIS}/Sensors"
        sensors = self._sensors()
        if expand in EXPAND_MEMBERS:
            members = sensors
        else:
            self._unsupported_expand(uri, expand)
            members = [ref(s["@odata.id"]) for s in sensors]
        return collection(
            uri,
            "#SensorCollection.SensorCollection",
            "Sensor Collection for the 2U24 Chassis",
            members,
            Description="A collection of System Sensors",
        )

    def get_sensor(self, iom, sensor, expand=None):
        for s in self._sensors():
            if s["Id"] == sensor:
                self._unsupported_expand(s["@odata.id"], expand)
                return s
        raise RedfishError(404, f"{CHASSIS}/Sensors/{sensor}: no such sensor")

    # Management network

    def get_managers(self, iom, expand=None):
        uri = f"{ROOT}/Managers"
        self._unsupported_expand(uri, expand)
        return {
            "Context": "/redfish/v1/$metadata#ManagerCollection.ManagerCollection",
            **collection(
                uri,
                "#ManagerCollection.ManagerCollection",
                "Manager Collection",
                [ref(f"{uri}/{name}") for name in self._iom_order(iom)],
            ),
        }

    def get_mgmt_interfaces(self, iom, target, expand=None):
        uri = f"{ROOT}/Managers/{target}/EthernetInterfaces"
        self._unsupported_expand(uri, expand)
        return collection(
            uri,
            "#EthernetInterfaceCollection.EthernetInterfaceCollection",
            "Ethernet Interface Collection",
            [ref(f"{uri}/1")],
        )

    def _mgmt_interface(self, name):
        iom = self.shelf.iom(name)
        mgmt = iom.mgmt
        address = {"Address": mgmt.address, "Gateway": mgmt.gateway, "SubnetMask": mgmt.netmask}
        return {
            "@odata.id": f"{ROOT}/Managers/{name}/EthernetInterfaces/1",
            "@odata.type": "#EthernetInterface.v1_10_0.EthernetInterface",
            "DHCPv4": {"DHCPEnabled": mgmt.dhcp},
            "FQDN": mgmt.fqdn,
            "HostName": mgmt.hostname,
            "IPv4Addresses": [{**address, "AddressOrigin": "DHCP" if mgmt.dhcp else "Static"}],
            "IPv4StaticAddresses": [] if mgmt.dhcp else [address],
            "IPv6Addresses": [{"Address": _link_local(mgmt.mac), "AddressOrigin": "LinkLocal", "PrefixLength": 64}],
            "Id": "1",
            "LinkStatus": "LinkUp",
            "MACAddress": mgmt.mac.upper(),
            "MTUSize": 1500,
            "Name": "BMC External Ethernet",
            "NameServers": list(mgmt.nameservers),
            "StaticNameServers": [],
            "Status": _status("Enabled"),
        }

    def get_mgmt_interface(self, iom, target, expand=None):
        self._unsupported_expand(f"{ROOT}/Managers/{target}/EthernetInterfaces/1", expand)
        return self._mgmt_interface(target)

    def set_mgmt_interface(self, iom, target, data):
        """What ``jbof.set_mgmt_ip`` sends. Changing the address does not move the listening socket."""
        uri = f"{ROOT}/Managers/{target}/EthernetInterfaces/1"
        self._check_keys(
            uri, data, ["DHCPv4", "FQDN", "HostName", "IPv4StaticAddresses", "IPv6StaticAddresses", "NameServers"]
        )
        mgmt = self.shelf.iom(target).mgmt
        if "DHCPv4" in data:
            mgmt.dhcp = _bool(uri, data["DHCPv4"], "DHCPEnabled")
        if "IPv4StaticAddresses" in data:
            mgmt.address, mgmt.gateway, mgmt.netmask = _ipv4_static(uri, data["IPv4StaticAddresses"])
        if "IPv6StaticAddresses" in data:
            mgmt.ipv6_static = list(data["IPv6StaticAddresses"])
        if "FQDN" in data:
            mgmt.fqdn = data["FQDN"]
        if "HostName" in data:
            mgmt.hostname = data["HostName"]
        if "NameServers" in data:
            mgmt.nameservers = list(data["NameServers"])
        return self._mgmt_interface(target)

    # Fabric

    def get_network_device_functions(self, iom, target, expand=None):
        uri = f"{ROOT}/Chassis/{target}/NetworkAdapters/1/NetworkDeviceFunctions"
        self._unsupported_expand(uri, expand)
        return collection(
            uri,
            "#NetworkDeviceFunctionCollection.NetworkDeviceFunctionCollection",
            "Network Device Function Collection",
            [ref(f"{uri}/Ethernet{port.number}") for port in self.shelf.iom(target).ports],
        )

    def _port(self, target, port):
        for p in self.shelf.iom(target).ports:
            if p.number == int(port):
                return p
        raise RedfishError(404, f"{target} Ethernet{port}: no such fabric port")

    def _fabric_interface(self, target, port):
        iom = self.shelf.iom(target)
        address = {"Address": port.address, "Gateway": port.gateway, "SubnetMask": port.netmask}
        # The shelf formats the link-local address with extra colons and reports empty SLAAC and
        # gateway addresses as ":::::::"; copied as recorded.
        link_local = _link_local(port.mac).replace("fe80::", "fe80::::", 1)
        # An empty port (no cable or transceiver) reports these instead, as port 2 of each IOM did.
        speed, fec, transceiver = (100000, "ReedSolomon", "Copper") if port.cabled else (15, "Reserved", "NotPresent")
        return {
            "@odata.id": f"{ROOT}/Chassis/{target}/NetworkAdapters/1/NetworkDeviceFunctions/Ethernet{port.number}"
            "/EthernetInterfaces/1",
            "@odata.type": "#EthernetInterface.v1_10_0.EthernetInterface",
            "AutoNeg": False,
            "DHCPv4": {"DHCPEnabled": port.dhcp},
            "HostName": "",
            # Not verified: what a port with DHCP enabled and no DHCP server reports.
            "IPv4Addresses": [] if port.dhcp else [address],
            "IPv4StaticAddresses": [] if port.dhcp else [address],
            "IPv6Addresses": [{"Address": link_local}, {"Address": ":::::::", "AddressOrigin": "SLAAC"}],
            "IPv6DefaultGateway": ":::::::",
            "Id": "1",
            "InterfaceEnabled": port.enabled,
            "LinkStatus": "LinkUp" if iom.link_up(port) else "LinkDown",
            "MACAddress": port.mac,
            "MTUSize": port.mtu,
            "Name": "NVMeoF Ethernet Interface",
            "Oem": {
                "VikingEnterpriseSolutions": {
                    "@odata.type": "#VikingExtensions.v1_0_0.EthernetInterfaceOptions",
                    "AutoNegFEC": 2,
                    "AutoNegPort": port.number,
                    "AutoNegSpeed": 8,
                    "DCBXEnabled": False,
                    "EthPortMTU": port.mtu,
                    "FlowControlPriority": 7,
                    "FlowControlType": "802.3x",
                    "ForwardErrorCorrection": fec,
                    "LLDPEnabled": False,
                    "Port": port.number,
                    "Transceiver": transceiver,
                },
            },
            "SpeedMbps": speed,
            "VLAN": {"VLANEnable": False, "VLANId": 4095},
        }

    def get_fabric_interface(self, iom, target, port, expand=None):
        port = self._port(target, port)
        self._unsupported_expand(f"{target} Ethernet{port.number}", expand)
        return self._fabric_interface(target, port)

    def set_fabric_interface(self, iom, target, port, data):
        """What ``jbof.hardwire_shelf`` and ``jbof.unwire_shelf`` send."""
        port = self._port(target, port)
        uri = f"{target} Ethernet{port.number}"
        self._check_keys(uri, data, ["DHCPv4", "IPv4StaticAddresses", "MTUSize", "InterfaceEnabled"])
        if "DHCPv4" in data:
            port.dhcp = _bool(uri, data["DHCPv4"], "DHCPEnabled")
        if "IPv4StaticAddresses" in data:
            port.address, port.gateway, port.netmask = _ipv4_static(uri, data["IPv4StaticAddresses"])
        if "MTUSize" in data:
            if not isinstance(data["MTUSize"], int):
                raise RedfishError(400, f"{uri}: MTUSize must be an integer")
            port.mtu = data["MTUSize"]
        if "InterfaceEnabled" in data:
            if not isinstance(data["InterfaceEnabled"], bool):
                raise RedfishError(400, f"{uri}: InterfaceEnabled must be a boolean")
            port.enabled = data["InterfaceEnabled"]
        return self._fabric_interface(target, port)

    def reset_fabric_card(self, iom, target, data):
        """``jbof.reset_fabric_card``. A real GracefulRestart takes about 28 s; this one is immediate."""
        uri = f"{target} VikingEnterpriseSolutions.Reset"
        self._check_keys(uri, data, ["ResetType"])
        reset_type = data.get("ResetType")
        if reset_type not in ("ForceOff", "ForceRestart", "GracefulRestart", "On"):
            raise RedfishError(400, f"{uri}: ResetType {reset_type!r} is not allowed")
        card = self.shelf.iom(target)
        card.fabric_card_resets.append(reset_type)
        card.fabric_card_on = reset_type != "ForceOff"
        return {}


def _bool(uri, value, key):
    if not isinstance(value, dict) or not isinstance(value.get(key), bool):
        raise RedfishError(400, f'{uri}: expected {{"{key}": <boolean>}}')
    return value[key]


def _ipv4_static(uri, value):
    """(address, gateway, netmask) from an IPv4StaticAddresses list with one entry."""
    if not isinstance(value, list) or len(value) != 1 or not isinstance(value[0], dict):
        raise RedfishError(400, f"{uri}: expected one IPv4StaticAddresses entry")
    entry = value[0]
    try:
        return entry["Address"], entry.get("Gateway", "0.0.0.0"), entry["SubnetMask"]
    except KeyError as e:
        raise RedfishError(400, f"{uri}: IPv4StaticAddresses entry lacks {e}")


def _link_local(mac):
    """The EUI-64 IPv6 link-local address for a MAC address."""
    octets = [int(x, 16) for x in mac.split(":")]
    octets[0] ^= 0x02
    eui = octets[:3] + [0xFF, 0xFE] + octets[3:]
    groups = [f"{eui[i] << 8 | eui[i + 1]:x}" for i in range(0, 8, 2)]
    return "fe80::" + ":".join(groups)
