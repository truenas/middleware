import contextlib
import copy
import errno
import logging
import os
import pathlib
import tempfile
import typing

import yaml

from middlewared.plugins.apps.schema_construction_utils import CONTEXT_KEY_NAME
from middlewared.plugins.apps.utils import run
from middlewared.service_exception import CallError
from middlewared.utils import sw_version
from middlewared.utils.io import write_if_changed
from middlewared.utils.yaml import safe_yaml_load

from .path import (
    get_installed_app_config_path,
    get_installed_app_rendered_dir_path,
    get_installed_app_version_path,
    get_installed_custom_app_compose_file,
)
from .utils import dump_yaml

logger = logging.getLogger("app_lifecycle")


def get_rendered_template_config_of_app(app_name: str, version: str) -> dict[str, typing.Any]:
    rendered_config = {}
    for rendered_file in get_rendered_templates_of_app(app_name, version):
        with contextlib.suppress(FileNotFoundError, yaml.YAMLError):
            with open(rendered_file, 'r') as f:
                if (data := safe_yaml_load(f)) is not None:
                    rendered_config.update(data)

    return rendered_config


def get_rendered_templates_of_app(app_name: str, version: str) -> list[str]:
    result = []
    for entry in pathlib.Path(get_installed_app_rendered_dir_path(app_name, version)).iterdir():
        if entry.is_file() and entry.name.endswith('.yaml'):
            result.append(entry.as_posix())
    return result


def write_new_app_config(app_name: str, version: str, values: dict[str, typing.Any]) -> None:
    app_config_path = get_installed_app_config_path(app_name, version)
    write_if_changed(app_config_path, dump_yaml(values), perms=0o600, raise_error=False)


def get_current_app_config(app_name: str, version: str) -> dict[str, typing.Any]:
    with open(get_installed_app_config_path(app_name, version), 'r') as f:
        return safe_yaml_load(f, dict)


def render_compose_templates(app_version_path: str, values_file_path: str) -> None:
    logger.debug(
        'Rendering compose templates for app version path %r with values file %r', app_version_path, values_file_path
    )
    cp = run(
        ['/usr/bin/apps_render_app', 'render', '--path', app_version_path, '--values', values_file_path],
        # FIXME: Remove docker_sdk_shim in 29.
        # TrueNAS no longer ships the docker SDK, but apps libraries up to 2.3.22 import it. Installed apps keep their
        # library.
        env={**os.environ, 'PYTHONPATH': os.path.join(os.path.dirname(__file__), 'docker_sdk_shim')},
    )
    if cp.returncode == os.EX_CONFIG:
        # The app library refused the values and stderr holds the reason for the user
        raise CallError(cp.stderr.strip(), errno.EINVAL)
    if cp.returncode != 0:
        # FIXME: We probably want to log app related issues to it's own logging file so as to not spam middleware
        raise CallError(f'Failed to render compose templates: {cp.stderr}')
    logger.debug('Compose templates rendered successfully for app version path %r', app_version_path)


def update_app_config(app_name: str, version: str, values: dict[str, typing.Any], custom_app: bool = False) -> None:
    if custom_app:
        write_new_app_config(app_name, version, values)
        compose_file_path = get_installed_custom_app_compose_file(app_name, version)
        write_if_changed(compose_file_path, dump_yaml(values), perms=0o600, raise_error=False)
    else:
        with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=True) as tmp_file:
            tmp_file.write(dump_yaml(values))
            tmp_file.flush()

            render_compose_templates(
                get_installed_app_version_path(app_name, version), tmp_file.name
            )
        write_new_app_config(app_name, version, values)


def get_action_context(app_name: str) -> dict[str, typing.Any]:
    # TODO: See what needs to be added/removed here
    return copy.deepcopy({
        'operation': None,
        'is_install': False,
        'is_rollback': False,
        'is_update': False,
        'is_upgrade': False,
        'upgrade_metadata': {},
        'app_name': app_name,
        'app_metadata': {},
    })


def add_context_to_values(
    app_name: str, values: dict[str, typing.Any], app_metadata: dict[str, typing.Any], *,
    install: bool = False, update: bool = False,
    upgrade: bool = False, upgrade_metadata: dict[str, typing.Any] | None = None, rollback: bool = False,
) -> dict[str, typing.Any]:
    assert install or update or upgrade or rollback, 'At least one of install, update, rollback or upgrade must be True'
    assert sum([install, rollback, update, upgrade]) <= 1, 'Only one of install, update, or upgrade can be True.'
    if upgrade:
        assert upgrade_metadata is not None, 'upgrade_metadata must be specified if upgrade is True.'

    action_context = get_action_context(app_name)

    operation_map = {
        'INSTALL': install,
        'ROLLBACK': rollback,
        'UPDATE': update,
        'UPGRADE': upgrade,
    }

    for operation, _ in filter(lambda i: i[1], operation_map.items()):
        action_context.update({
            'operation': operation,
            'app_metadata': app_metadata,
            f'is_{operation.lower()}': True,
            'scale_version': sw_version(),
            **({'upgrade_metadata': upgrade_metadata} if operation == 'UPGRADE' else {})
        })

    values[CONTEXT_KEY_NAME] = action_context

    return values
