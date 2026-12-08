from middlewared.plugins.apps.ix_apps.docker.utils import PROJECT_KEY
from middlewared.service import ServiceContext
from middlewared.utils.docker import DockerStream

from .state_management import validate_state


def process(context: ServiceContext) -> None:
    filters = {
        'type': ['container'],
        'event': [
            'create', 'destroy', 'detach', 'die', 'health_status', 'kill', 'unpause',
            'oom', 'pause', 'rename', 'resize', 'restart', 'start', 'stop', 'update',
        ]
    }
    with DockerStream('GET', '/events', {'filters': filters}) as stream:
        for container_event in stream.json_lines():
            if not isinstance(container_event, dict):
                continue

            if project := container_event.get('Actor', {}).get('Attributes', {}).get(PROJECT_KEY):
                context.middleware.send_event('docker.events', 'ADDED', id=project, fields=container_event)


def setup_docker_events(context: ServiceContext) -> None:
    if not context.run_coroutine(validate_state(context, False)):
        return

    try:
        process(context)
    except Exception:
        if not context.call_sync2(context.s.service.started, 'docker'):
            # This is okay and can happen when docker is stopped
            return
        raise
