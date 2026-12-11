#!/usr/bin/env python3
"""HTTPS server for the fake ES24N: one listener per IOM, both serving the same shelf.

In a test::

    with FakeES24N(Shelf(drives=4)) as fake:
        RedfishClient(fake.urls[0], 'Admin', fake.shelf.password)

From a shell (standard library and the ``openssl`` command only)::

    python3 -m middlewared.test.integration.fake_servers.es24n.server \\
        --iom1 10.0.0.1:443 --iom2 10.0.0.2:443 [--password PASSWORD] [--drives N]

A self-signed certificate is generated at startup; middleware does not verify it.
"""

import argparse
import contextlib
import http.server
import os
import shutil
import signal
import ssl
import subprocess
import tempfile
import threading

from .model import IOM_NAMES, Shelf
from .redfish import RedfishService


def _self_signed_context(directory):
    certfile, keyfile = os.path.join(directory, "cert.pem"), os.path.join(directory, "key.pem")
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "ec",
            "-pkeyopt",
            "ec_paramgen_curve:prime256v1",
            "-nodes",
            "-subj",
            "/CN=fake-es24n",
            "-days",
            "7",
            "-keyout",
            keyfile,
            "-out",
            certfile,
        ],
        check=True,
        capture_output=True,
    )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(certfile, keyfile)
    return context


class _Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "fake-es24n"

    def _serve(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        response = self.server.service.handle(self.server.iom, self.command, self.path, dict(self.headers), body)
        self.send_response(response.status)
        for name, value in response.headers.items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(response.body)))
        self.end_headers()
        self.wfile.write(response.body)
        # The real shelf closes every connection (Connection: close).
        self.close_connection = True

    do_GET = do_POST = do_PATCH = do_DELETE = _serve

    def log_message(self, format, *args):
        pass


class _Server(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, service, iom, context):
        super().__init__(address, _Handler)
        self.service = service
        self.iom = iom
        self.context = context

    def get_request(self):
        sock, address = super().get_request()
        # The handshake runs in the request's thread, not the accept loop.
        return self.context.wrap_socket(sock, server_side=True, do_handshake_on_connect=False), address

    def finish_request(self, request, client_address):
        try:
            request.do_handshake()
        except (ssl.SSLError, OSError):
            return
        super().finish_request(request, client_address)


class FakeES24N:
    """Serve ``shelf`` on one address per IOM. Port 0 picks a free port.

    ``urls`` and ``mgmt_ips`` (``host:port``, which middleware's Redfish clients accept as an IP)
    are in IOM order.
    """

    def __init__(self, shelf=None, addresses=(("127.0.0.1", 0), ("127.0.0.1", 0))):
        self.shelf = shelf or Shelf()
        self.service = RedfishService(self.shelf)
        self.addresses = addresses
        self.servers = []
        self.threads = []
        self.tmpdir = None

    def start(self):
        self.tmpdir = tempfile.mkdtemp(prefix="fake-es24n-")
        try:
            context = _self_signed_context(self.tmpdir)
            for iom, address in zip(IOM_NAMES, self.addresses):
                server = _Server(address, self.service, iom, context)
                self.servers.append(server)
                # A short poll interval keeps stop() quick (shutdown() waits for the next poll).
                thread = threading.Thread(
                    target=server.serve_forever, kwargs={"poll_interval": 0.05}, name=f"fake-es24n-{iom}", daemon=True
                )
                thread.start()
                self.threads.append(thread)
        except Exception:
            self.stop()
            raise
        return self

    def stop(self):
        for server in self.servers:
            server.shutdown()
            server.server_close()
        for thread in self.threads:
            thread.join()
        self.servers, self.threads = [], []
        if self.tmpdir:
            shutil.rmtree(self.tmpdir, ignore_errors=True)
            self.tmpdir = None

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc):
        self.stop()

    @property
    def mgmt_ips(self):
        result = []
        for server in self.servers:
            host, port = server.server_address[:2]
            result.append(f"{host}:{port}" if port != 443 else host)
        return result

    @property
    def urls(self):
        return [f"https://{ip}" for ip in self.mgmt_ips]


def _address(value):
    host, _, port = value.rpartition(":")
    return host, int(port)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--iom1", type=_address, required=True, metavar="HOST:PORT")
    parser.add_argument("--iom2", type=_address, required=True, metavar="HOST:PORT")
    parser.add_argument("--password", help="Admin password (default: the model default)")
    parser.add_argument("--drives", type=int, default=0, help="populate slots 1..N")
    args = parser.parse_args()

    shelf = Shelf(drives=args.drives, mgmt_addresses=(args.iom1[0], args.iom2[0]))
    if args.password:
        shelf.set_password(args.password)
    stopped = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stopped.set())
    with FakeES24N(shelf, (args.iom1, args.iom2)) as fake:
        print(f"fake ES24N {shelf.uuid} serving {', '.join(fake.urls)}", flush=True)
        with contextlib.suppress(KeyboardInterrupt):
            stopped.wait()


if __name__ == "__main__":
    main()
