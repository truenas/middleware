"""
A small client for the Docker Engine API on the local socket.

It sends the few requests that middleware and ixdiagnose need, so they do not need the docker SDK.
https://docs.docker.com/reference/api/engine/
"""

from collections.abc import Iterator
import contextlib
import http.client
import json
import socket
from typing import Any, Self
from urllib.parse import urlencode

from middlewared.service_exception import CallError

DOCKER_SOCKET = "/var/run/docker.sock"
# Docker Compose puts this label on every container, network and volume of a project.
PROJECT_KEY = "com.docker.compose.project"
# The docker SDK uses the same timeout for requests that are not streamed.
DOCKER_TIMEOUT = 60


class DockerError(CallError):
    """An error response from the Docker daemon. `status` is the HTTP status, for example 404."""

    def __init__(self, status: int, message: str) -> None:
        self.status = status
        super().__init__(message)


class UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, timeout: float | None) -> None:
        super().__init__("localhost", timeout=timeout)
        # http.client forgets `sock` when the response closes the connection. Keep it so that
        # DockerStream.stop() can always shut it down.
        self.unix_sock: socket.socket | None = None

    def connect(self) -> None:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        # Store the socket first, so that close() also closes it when connect() fails.
        self.sock = self.unix_sock = sock
        sock.settimeout(self.timeout)
        sock.connect(DOCKER_SOCKET)


def open_response(
    method: str,
    path: str,
    query: dict[str, Any] | None = None,
    body: Any = None,
    headers: dict[str, str] | None = None,
    timeout: float | None = DOCKER_TIMEOUT,
    conn: UnixHTTPConnection | None = None,
) -> tuple[UnixHTTPConnection, http.client.HTTPResponse]:
    """
    Send a request and return the connection and the response. Raise `DockerError` for an error response.

    A dict in `query`, such as `filters`, is sent as JSON, as the Docker API expects. Without `conn`, this opens a
    new connection.
    """
    if query:
        params: dict[str, Any] = {}
        for key, value in query.items():
            params[key] = json.dumps(value) if isinstance(value, dict) else value
        path = f"{path}?{urlencode(params)}"

    headers = dict(headers or {})
    data = None
    if body is not None:
        data = json.dumps(body)
        headers["Content-Type"] = "application/json"

    with contextlib.ExitStack() as cleanup:
        if conn is None:
            conn = UnixHTTPConnection(timeout)
        # A failed request can leave data on the connection. http.client opens a new connection for the next request.
        cleanup.callback(conn.close)
        conn.request(method, path, data, headers)
        response = conn.getresponse()
        # When Docker closes the connection after the response, the response owns the socket.
        cleanup.callback(response.close)
        if response.status < 400:
            # The caller closes them now.
            cleanup.pop_all()
            return conn, response

        error = response.read()

    try:
        message = json.loads(error)["message"]
    except (ValueError, KeyError, TypeError):
        message = error.decode(errors="replace") or response.reason
    raise DockerError(response.status, message)


def docker_connection() -> contextlib.closing[UnixHTTPConnection]:
    """Return a connection for several `docker_request()` calls. Docker keeps it open between requests."""
    return contextlib.closing(UnixHTTPConnection(DOCKER_TIMEOUT))


def docker_request(
    method: str,
    path: str,
    query: dict[str, Any] | None = None,
    body: Any = None,
    conn: UnixHTTPConnection | None = None,
) -> Any:
    """
    Send a request and return the decoded JSON response, or None when the response is empty.

    Give `conn` from `docker_connection()` to send several requests on one connection, for example in a loop.
    """
    if conn is None:
        with docker_connection() as conn:
            return docker_request(method, path, query, body, conn)

    conn, response = open_response(method, path, query, body, conn=conn)
    with contextlib.ExitStack() as cleanup:
        # A failed read leaves data on the connection, so do not use it again.
        cleanup.callback(conn.close)
        with response:
            data = response.read()
        cleanup.pop_all()

    return json.loads(data) if data else None


class DockerStream:
    """
    A streamed response, such as events, image pull progress or container logs.

    Another thread can call `stop()`. A blocked read then returns and the iteration ends.
    """

    def __init__(
        self, method: str, path: str, query: dict[str, Any] | None = None, headers: dict[str, str] | None = None
    ) -> None:
        self.conn, self.response = open_response(method, path, query, headers=headers, timeout=None)
        self.stopped = False

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *args: object) -> None:
        self.response.close()
        self.conn.close()

    def stop(self) -> None:
        self.stopped = True
        if self.conn.unix_sock is not None:
            with contextlib.suppress(OSError):
                self.conn.unix_sock.shutdown(socket.SHUT_RDWR)

    def lines(self) -> Iterator[bytes]:
        try:
            yield from self.response
        except (http.client.HTTPException, OSError):
            if not self.stopped:
                raise

    def json_lines(self) -> Iterator[Any]:
        for line in self.lines():
            if line.strip():
                yield json.loads(line)

    def log_entries(self, tty: bool) -> Iterator[bytes]:
        """
        Return the log entries of a container.

        With a TTY, the logs are plain lines. Without a TTY, Docker puts an 8-byte header before each entry. The
        last 4 bytes of the header are the size of the entry.
        """
        if tty:
            yield from self.lines()
            return

        try:
            while len(header := self.response.read(8)) == 8:
                yield self.response.read(int.from_bytes(header[4:], "big"))
        except (http.client.HTTPException, OSError):
            if not self.stopped:
                raise
