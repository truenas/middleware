"""Test control for a fake ES24N: change the shelf behind middleware's back and see what it sent.

``Control.handle`` is transport-agnostic; ``ControlServer`` serves it over plain HTTP. In a VM,
``guest.py`` binds it to the guest's loopback and tests reach it through the guest's SSH.

GET  /state                  the shelf: identity, credentials, fabric ports, populated slots
GET  /requests               the Redfish requests served, and those the model could not handle
POST /reset                  configuration reset (``Shelf.reset``)
POST /replace                another shelf in its place: {"serial"?, "uuid"?, "password"?}
POST /password               {"password"}
POST /expire_sessions        forget every Redfish session
POST /drives/insert          {"slot", "serial"?}
POST /drives/remove          {"slot"}
POST /drives/power           {"slot", "on"}

POSTs return the new state, or a 500 error if the shelf changed but applying the change (in a VM,
to the guest) failed. Cabling is not here: in a VM it follows the data NICs' carrier.
"""

import http.server
import json
import threading

__all__ = ["Control", "ControlServer"]


class ControlError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class Control:
    def __init__(self, shelf):
        self.shelf = shelf
        self.routes = {
            ("GET", "/state"): lambda data: self.state(),
            ("GET", "/requests"): lambda data: self.requests(),
            ("POST", "/reset"): lambda data: self.shelf.reset(),
            ("POST", "/replace"): self._replace,
            ("POST", "/password"): self._set_password,
            ("POST", "/expire_sessions"): lambda data: self.shelf.expire_sessions(),
            ("POST", "/drives/insert"): self._insert_drive,
            ("POST", "/drives/remove"): lambda data: self.shelf.remove_drive(self._slot(data)),
            ("POST", "/drives/power"): self._power_drive,
        }

    def handle(self, method, path, data=None):
        """Returns (HTTP status, JSON-serializable body)."""
        try:
            route = self.routes.get((method, path.rstrip("/")))
            if route is None:
                raise ControlError(404, f"{method} {path}: no such control")
            if data is not None and not isinstance(data, dict):
                raise ControlError(400, "body is not a JSON object")
            result = route(data or {})
        except ControlError as e:
            return e.status, {"error": str(e)}
        if method == "POST":
            if errors := self.shelf.notify():
                return 500, {"error": f"the shelf changed, but applying it failed: {'; '.join(errors)}"}
            return 200, self.state()
        return 200, result

    def state(self):
        shelf = self.shelf
        with shelf.lock:
            return {
                "number": shelf.number,
                "serial": shelf.serial,
                "uuid": shelf.uuid,
                "username": shelf.username,
                "password": shelf.password,
                "sessions": len(shelf.sessions),
                "ioms": {
                    iom.name: {
                        "mgmt_address": iom.mgmt.address,
                        "fabric_card_on": iom.fabric_card_on,
                        "ports": {
                            str(port.number): {
                                "mac": port.mac,
                                "dhcp": port.dhcp,
                                "address": port.address,
                                "netmask": port.netmask,
                                "mtu": port.mtu,
                                "enabled": port.enabled,
                                "cabled": port.cabled,
                                "link_up": iom.link_up(port),
                            }
                            for port in iom.ports
                        },
                    }
                    for iom in shelf.ioms
                },
                "slots": {
                    str(slot.number): {
                        "serial": slot.drive.serial,
                        "powered": slot.drive.powered,
                        "nqn": shelf.nqn(slot.number),
                    }
                    for slot in shelf.slots
                    if slot.drive is not None
                },
            }

    def requests(self):
        with self.shelf.lock:
            return {
                "requests": [list(r) for r in self.shelf.requests],
                "unhandled": [list(r) for r in self.shelf.unhandled],
            }

    @staticmethod
    def _fields(data, required, optional=()):
        unknown = set(data) - set(required) - set(optional)
        if unknown:
            raise ControlError(400, f"unknown fields: {', '.join(sorted(unknown))}")
        missing = [name for name in required if name not in data]
        if missing:
            raise ControlError(400, f"missing fields: {', '.join(missing)}")
        for name, value in data.items():
            if not isinstance(value, str):
                raise ControlError(400, f"{name} must be a string")
        return data

    def _replace(self, data):
        self.shelf.replace(**self._fields(data, [], ["serial", "uuid", "password"]))

    def _set_password(self, data):
        self.shelf.set_password(self._fields(data, ["password"])["password"])

    def _slot(self, data, optional=()):
        unknown = set(data) - {"slot", *optional}
        if unknown:
            raise ControlError(400, f"unknown fields: {', '.join(sorted(unknown))}")
        slot = data.get("slot")
        if not isinstance(slot, int) or isinstance(slot, bool) or not 1 <= slot <= len(self.shelf.slots):
            raise ControlError(400, f"slot must be an integer from 1 to {len(self.shelf.slots)}")
        return slot

    def _insert_drive(self, data):
        slot = self._slot(data, ["serial"])
        serial = data.get("serial")
        if serial is not None and not isinstance(serial, str):
            raise ControlError(400, "serial must be a string")
        with self.shelf.lock:
            if self.shelf.slot(slot).drive is not None:
                raise ControlError(409, f"slot {slot} is not empty")
            self.shelf.insert_drive(slot, serial)

    def _power_drive(self, data):
        slot = self._slot(data, ["on"])
        if not isinstance(data.get("on"), bool):
            raise ControlError(400, "on must be a boolean")
        with self.shelf.lock:
            drive = self.shelf.slot(slot).drive
            if drive is None:
                raise ControlError(409, f"slot {slot} is empty")
            drive.powered = data["on"]


class _Handler(http.server.BaseHTTPRequestHandler):
    def _respond(self, method):
        data = None
        if length := int(self.headers.get("Content-Length") or 0):
            try:
                data = json.loads(self.rfile.read(length))
            except ValueError:
                status, body = 400, {"error": "body is not JSON"}
                return self._send(status, body)
        self._send(*self.server.control.handle(method, self.path, data))

    def _send(self, status, body):
        payload = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        self._respond("GET")

    def do_POST(self):
        self._respond("POST")

    def log_message(self, format, *args):
        pass


class ControlServer:
    """Serve ``Control`` over HTTP at ``address`` (host, port) on a background thread."""

    def __init__(self, shelf, address):
        self.httpd = http.server.ThreadingHTTPServer(address, _Handler)
        self.httpd.control = Control(shelf)
        self.thread = threading.Thread(target=self.httpd.serve_forever, name="fake-es24n-control", daemon=True)

    @property
    def url(self):
        host, port = self.httpd.server_address[:2]
        return f"http://{host}:{port}"

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join()
