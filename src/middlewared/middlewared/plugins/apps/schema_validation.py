from __future__ import annotations

from collections.abc import Generator
from pathlib import Path
from typing import Any

from middlewared.api.current import AppEntry, AppOptions
from middlewared.service import ServiceContext, ValidationErrors

from .ix_apps.path import is_app_mounts_path
from .resources import certificate_choices, used_ports
from .schema_construction_utils import (
    NOT_PROVIDED,
    RESERVED_NAMES,
    USER_VALUES,
    construct_schema,
    hidden_by_show_if,
    show_if_context,
)

VALIDATION_REF_MAPPING = {
    'definitions/certificate',
    'definitions/port',
    'normalize/acl',
}
# FIXME: See which are no longer valid
# https://github.com/truenas/middleware/blob/249ed505a121e5238e225a89d3a1fa60f2e55d27/src/middlewared/middlewared/
# plugins/chart_releases_linux/validation.py#L13


async def validate_values(
    context: ServiceContext, app_version_details: dict[str, Any], new_values: dict[str, Any], update: bool,
    app_data: AppEntry | None, options: AppOptions,
) -> dict[str, Any]:
    for k in RESERVED_NAMES:
        new_values.pop(k[0], None)

    config: USER_VALUES = NOT_PROVIDED if app_data is None or app_data.config is None else app_data.config

    result = construct_schema(app_version_details, new_values, update, config)
    verrors = result['verrors']
    new_values = result['new_values']
    schema_name = result['schema_name']

    verrors.check()

    # If schema is okay, we see if we have question specific validation to be performed
    questions = {}
    for variable in app_version_details['schema']['questions']:
        questions[variable['variable']] = variable
    for key in filter(lambda k: k in questions, new_values):
        await validate_question(
            context=context,
            verrors=verrors,
            value=new_values[key],
            question=questions[key],
            schema_name=f'{schema_name}.{questions[key]["variable"]}',
            app_data=app_data,
        )

    host_paths = list(host_paths_in_answers(app_version_details['schema']['questions'], new_values))
    if host_paths and not options.force_path_conflicts:
        await context.call2(context.s.filesystem.compatibility.validate_paths, verrors, host_paths, 'app')

    verrors.check()

    return new_values


def question_host_paths(
    app_version_details: dict[str, Any], values: dict[str, Any], update: bool, old_values: USER_VALUES | None = None,
) -> list[str]:
    """Return the `hostpath` answers that `validate_values` with the same arguments checks.
    `construct_schema` fills the defaults of `values` first.
    An answer to a question that `show_if` hides is not returned."""
    if old_values is None:
        old_values = NOT_PROVIDED
    new_values = construct_schema(app_version_details, values, update, old_values)['new_values']
    return list(host_paths_in_answers(app_version_details['schema']['questions'], new_values))


def host_paths_in_answers(questions: list[dict[str, Any]], values: dict[str, Any]) -> Generator[str]:
    eval_context = show_if_context(questions, values)
    for question in questions:
        if question['variable'] not in values or hidden_by_show_if(question['schema'], eval_context):
            continue
        yield from host_paths_in_answer(question, values[question['variable']])


def host_paths_in_answer(question: dict[str, Any], value: Any) -> Generator[str]:
    schema = question['schema']
    if schema['type'] == 'dict' and schema.get('attrs') and isinstance(value, dict):
        yield from host_paths_in_answers(schema['attrs'], value)
    elif schema['type'] == 'list' and schema.get('items') and isinstance(value, list):
        for item in value:
            yield from host_paths_in_answer(schema['items'][0], item)
    elif schema['type'] == 'hostpath' and value:
        yield value


async def validate_question(
    context: ServiceContext, verrors: ValidationErrors, value: Any, question: dict[str, Any], schema_name: str,
    app_data: AppEntry | None,
) -> ValidationErrors:
    schema = question['schema']

    if schema['type'] == 'dict' and schema.get('attrs') and value:
        dict_attrs = {v['variable']: v for v in schema['attrs']}
        for k in filter(lambda k: k in dict_attrs, value):
            await validate_question(context, verrors, value[k], dict_attrs[k], f'{schema_name}.{k}', app_data)

    elif schema['type'] == 'list' and value:
        for index, item in enumerate(value):
            if schema['items']:
                await validate_question(
                    context, verrors, item, schema['items'][0],  # We will always have a single item schema
                    f'{schema_name}.{index}', app_data,
                )


    for validator_def in filter(lambda k: k in VALIDATION_REF_MAPPING, schema.get('$ref', [])):
        match validator_def:
            case 'definitions/certificate':
                func = validate_certificate
            case 'definitions/port':
                func = validate_port_available_on_node
            case 'normalize/acl':
                func = validate_acl_entries
            case _:
                raise ValueError(f'Unrecognized validator def {validator_def!r}')

        await func(context, verrors, value, schema_name, app_data)

    return verrors


async def validate_certificate(
    context: ServiceContext, verrors: ValidationErrors, value: Any, schema_name: str, app_data: AppEntry | None,
) -> None:
    if not value:
        return

    if not any(choice.id == value for choice in await certificate_choices(context)):
        verrors.add(schema_name, 'Unable to locate certificate.')
        return

    sub_verrors = await context.call2(
        context.s.certificate.cert_services_validation, value, schema_name, False,
    )
    if sub_verrors:
        verrors.extend(sub_verrors)


def _acl_path_has_data(path: str) -> bool:
    return next(Path(path).iterdir(), None) is not None


async def validate_acl_entries(
    context: ServiceContext, verrors: ValidationErrors, value: Any, schema_name: str, app_data: AppEntry | None,
) -> None:
    path = value.get('path')
    if not path or value.get('options', {}).get('force'):
        return

    if is_app_mounts_path(path):
        # Everything under the app mounts directory is created and owned by middleware, so whether it holds
        # data is not middleware's call to refuse a save over - a stored `force: false` on an ix volume would
        # otherwise make the config permanently unsavable once the app has written anything into its volume.
        # Skipping only drops the pre-flight message: filesystem.add_to_acl still refuses an unforced apply
        # over a populated path, and `force` is written in exactly one place - normalize_ix_volume - which
        # only ever sets it for the requesting app's own volume.
        return
    try:
        if await context.to_thread(_acl_path_has_data, path):
            verrors.add(schema_name, f'{path}: path contains existing data and `force` was not specified')
    except FileNotFoundError:
        verrors.add(schema_name, f'{path}: path does not exist')


async def validate_port_available_on_node(
    context: ServiceContext, verrors: ValidationErrors, value: Any, schema_name: str, app_data: AppEntry | None,
) -> None:
    for port_entry in (app_data.active_workloads.used_ports if app_data else []):
        for host_port in port_entry.host_ports:
            if value == host_port.host_port:
                # TODO: This still leaves a case where user has multiple ports in a single app and mixes
                #  them to the same value however in this case we will still get an error raised by docker.
                return

    if value in await used_ports(context) or value in await context.call2(context.s.port.ports_mapping, 'app'):
        verrors.add(schema_name, 'Port is already in use.')
