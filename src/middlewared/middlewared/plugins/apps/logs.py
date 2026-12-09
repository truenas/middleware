import errno
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

from dateutil.parser import ParserError, parse

from middlewared.api.current import (
    AppContainerLogsFollowTailEventSourceArgs,
    AppContainerLogsFollowTailEventSourceEvent,
)
from middlewared.event import EventSource
from middlewared.service import CallError
from middlewared.utils.docker import DockerError, DockerStream, docker_request
from middlewared.utils.timezone_choices import effective_timezone

from .ix_apps.utils import AppState


class AppContainerLogsFollowTailEventSource(
    EventSource[AppContainerLogsFollowTailEventSourceArgs]
):

    """
    Retrieve logs of a container/service in an app.
    """
    args = AppContainerLogsFollowTailEventSourceArgs
    event = AppContainerLogsFollowTailEventSourceEvent
    roles = ['APPS_READ']

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.logs_stream: DockerStream | None = None

    def validate_log_args(self, app_name: str, container_id: str) -> None:
        app = self.middleware.call_sync2(self.middleware.services.app.get_instance, app_name)
        if app.state not in (AppState.CRASHED.value, AppState.RUNNING.value, AppState.DEPLOYING.value):
            raise CallError(f'Unable to retrieve logs of {app_name!r} app in {app.state!r} state')

        if not any(c.id == container_id for c in app.active_workloads.container_details):
            raise CallError(f'Container "{container_id}" not found in app "{app_name}"', errno=errno.ENOENT)

    def run_sync(self) -> None:
        app_name = self.arg.app_name
        container_id = self.arg.container_id
        tail_lines: int | str = self.arg.tail_lines or 'all'

        self.validate_log_args(app_name, container_id)
        tz = ZoneInfo(effective_timezone(self.middleware.call_sync('system.general.config')['timezone']))
        try:
            container = docker_request('GET', f'/containers/{quote(container_id, safe="")}/json')
        except DockerError as e:
            if e.status == 404:
                raise CallError(f'Container "{container_id}" not found')
            raise

        query = {'stdout': 1, 'stderr': 1, 'follow': 1, 'timestamps': 1, 'tail': tail_lines}
        with DockerStream('GET', f'/containers/{container["Id"]}/logs', query) as self.logs_stream:
            for log_entry in map(bytes.decode, self.logs_stream.log_entries(container['Config']['Tty'])):
                # Event should contain a timestamp in RFC3339 format, we should parse it and supply it
                # separately so UI can highlight the timestamp giving us a cleaner view of the logs
                ts_raw = log_entry.split(maxsplit=1)[0].strip()
                timestamp: str | None
                try:
                    timestamp = str(parse(ts_raw).astimezone(tz))
                except (TypeError, ParserError):
                    timestamp = None
                else:
                    log_entry = log_entry.split(maxsplit=1)[-1].lstrip()

                self.send_event('ADDED', fields={'data': log_entry, 'timestamp': timestamp})

    async def cancel(self) -> None:
        await super().cancel()
        if self.logs_stream:
            self.logs_stream.stop()

    async def on_finish(self) -> None:
        self.logs_stream = None
