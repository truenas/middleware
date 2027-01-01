from __future__ import annotations

from middlewared.api.base import dump
from middlewared.api.current import AppCreate, AppUpdate
from middlewared.service import ServiceContext, ValidationErrors

from .crud import get_instance, resolve_catalog_version
from .custom_app_utils import validate_payload
from .ix_apps.host_paths import compose_bind_sources, shared_host_paths
from .ix_apps.lifecycle import get_current_app_config
from .ix_apps.path import get_installed_app_version_path
from .schema_validation import question_host_paths
from .utils import app_version


def requested_host_paths(context: ServiceContext, data: AppCreate | AppUpdate, app_name: str | None) -> list[str]:
    """Return the host paths that `app.create` or `app.update` with `data` checks."""
    raw = dump(data, secrets=True)
    if isinstance(data, AppCreate):
        custom_app = data.custom_app
    else:
        if app_name is None:
            verrors = ValidationErrors()
            verrors.add("app_name", "This field is required to check an update")
            verrors.check()
        assert app_name is not None
        app = get_instance(context, app_name)
        custom_app = app.custom_app
    if custom_app:
        return shared_host_paths(compose_bind_sources(validate_payload(raw, "data")))

    if isinstance(data, AppCreate):
        complete_app_details, version = resolve_catalog_version(context, data)
        return question_host_paths(complete_app_details.versions[version], raw["values"], False)

    version = app_version(app)
    config = get_current_app_config(app.id, version)
    config.update(raw["values"])
    app_version_details = context.call_sync2(
        context.s.catalog.app_version_details, get_installed_app_version_path(app.id, version)
    )
    return question_host_paths(app_version_details, config, True, app.config)
