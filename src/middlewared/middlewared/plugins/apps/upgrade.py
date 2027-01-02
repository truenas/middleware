from __future__ import annotations

import asyncio
import contextlib
import errno
import logging
import os
import subprocess
import tempfile
from typing import TYPE_CHECKING, Any

from packaging.version import InvalidVersion, Version
import yaml

from middlewared.alert.source.applications import AppUpdateAlert
from middlewared.api.base import dump
from middlewared.api.current import (
    AppBulkUpgradeJobResult,
    AppEntry,
    AppOptions,
    AppPullImages,
    AppUpgradeBulkEntry,
    AppUpgradeOptions,
    AppUpgradeSummary,
    AppUpgradeSummaryOptions,
    AppVersionInfo,
    CatalogAppVersionDetails,
    QueryOptions,
    ZFSResourceSnapshotCreateArgsData,
    ZFSResourceSnapshotDestroyArgsData,
)
from middlewared.plugins.catalog.utils import IX_APP_NAME, OFFICIAL_LABEL
from middlewared.service import CallError, ServiceContext, ValidationErrors
from middlewared.service_exception import InstanceNotFound
from middlewared.utils.yaml import safe_yaml_load

from .compose_utils import compose_action
from .ix_apps.lifecycle import add_context_to_values, get_current_app_config, update_app_config
from .ix_apps.path import get_installed_app_path
from .ix_apps.upgrade import upgrade_config
from .ix_apps.utils import dump_yaml
from .migration_utils import get_migration_scripts
from .pull_images import pull_images_internal
from .resources import get_app_volume_ds, get_hostpaths_datasets
from .schema_normalization import normalize_and_validate_values
from .schema_validation import question_host_paths
from .utils import (
    app_version,
    assert_app_usable,
    band_progress,
    child_job_progress,
    get_upgrade_snap_name,
    upgrade_summary_info,
)
from .version_utils import get_latest_version_from_app_versions

if TYPE_CHECKING:
    from middlewared.job import Job


logger = logging.getLogger('app_lifecycle')

APP_UPGRADE_ALERT_CACHE_KEY = 'app_upgrade_alert_apps'


async def upgrade_summary(
    context: ServiceContext, app_name: str, options: AppUpgradeSummaryOptions
) -> AppUpgradeSummary:
    app = await context.call2(context.s.app.get_instance, app_name)
    assert_app_usable(app)
    if app.upgrade_available is False:
        # A custom app's upgrades come from its images rather than the catalog, so only a catalog app
        # can be reporting "no upgrade" purely because there is nothing to compare against.
        if not app.custom_app and not await context.call2(context.s.catalog.train_data_available):
            raise CallError(
                f'Unable to determine upgrades for {app_name!r} because no app data is available from the '
                f'{OFFICIAL_LABEL!r} catalog', errno.ENODATA
            )

        raise CallError(f'No upgrade available for {app_name!r}')

    if app.custom_app:
        return upgrade_summary_info(app)

    try:
        versions_config = await get_versions(context, app, options.app_version)
    except ValidationErrors:
        # We want to safely handle the case where ix-app has only image updates available
        # but not a version upgrade of compose files
        # If we come at this point for an ix-app, it means that version upgrade was not available
        # and only image updates were available for ix-app
        if app.metadata['name'] == IX_APP_NAME and app.image_updates_available:
            return upgrade_summary_info(app)

        raise

    return AppUpgradeSummary(
        latest_version=versions_config['latest_version']['version'],
        latest_human_version=versions_config['latest_version']['human_version'],
        upgrade_version=versions_config['specified_version']['version'],
        upgrade_human_version=versions_config['specified_version']['human_version'],
        changelog=versions_config['specified_version']['changelog'],
        available_versions_for_upgrade=[
            AppVersionInfo(version=v['version'], human_version=v['human_version'])
            for v in versions_config['versions'].values()
            if Version(v['version']) > Version(app_version(app))
        ],
    )


async def upgrade_bulk(
    context: ServiceContext, job: Job, apps: list[AppUpgradeBulkEntry]
) -> list[AppBulkUpgradeJobResult]:
    results = []
    total = len(apps)
    for i, entry in enumerate(apps):
        app_name = entry.app_name
        job.set_progress(int(100 * i / total) if total else 0, f'Upgrading {app_name} [{i + 1} / {total}]')
        upgrade_job = await context.call2(
            context.s.app.upgrade_impl, app_name, entry.options,
            job_on_progress_cb=child_job_progress(
                job, 100 * i / total, 100 * (i + 1) / total, f'Upgrading {app_name} [{i + 1} / {total}]: ',
            ),
        )
        result = await upgrade_job.wait(raise_error=False)
        results.append(AppBulkUpgradeJobResult(
            app_name=app_name,
            error=upgrade_job.error,
            result=result,
        ))

    job.set_progress(100, 'Bulk upgrade complete')
    await update_app_upgrade_alert(context)
    return results


async def upgrade_app(context: ServiceContext, job: Job, app_name: str, options: AppUpgradeOptions) -> AppEntry:
    upgrade_job = await context.call2(context.s.app.upgrade_impl, app_name, options)
    try:
        app_instance = await job.wrap(upgrade_job)
    except asyncio.CancelledError:
        # Aborting this job only cancels the wrapping coroutine; forward the abort to the child
        # job actually performing the upgrade instead of letting it run to completion unobserved
        upgrade_job.abort()
        raise
    if app_instance.upgrade_available is False or app_instance.custom_app:
        # Refresh alerts when app reached latest version (remove from upgrade list) or
        # for custom apps where upgrade_available may not reflect image update status.
        # When user upgrades to an intermediate version, upgrade_available remains True
        # and the existing alert correctly stays in place.
        await update_app_upgrade_alert(context)

    return app_instance


def upgrade_impl(context: ServiceContext, job: Job, app_name: str, options: AppUpgradeOptions) -> AppEntry:
    app = context.call_sync2(context.s.app.get_instance, app_name, QueryOptions(extra={'retrieve_config': True}))
    assert_app_usable(app)
    if app.state == 'STOPPED':
        raise CallError('In order to upgrade an app, it must not be in stopped state')

    if app.upgrade_available is False:
        raise CallError(f'No upgrade available for {app_name!r}')

    if app.custom_app or app.metadata['name'] == IX_APP_NAME:
        job.set_progress(10, 'Pulling app images')
        try:
            # Custom apps always complete their upgrade here, so the job can be handed over for
            # precise progress reporting. ix-apps may only have image updates and can still fall
            # through to a version upgrade below, which would rewind an already-completed progress.
            pull_images_internal(
                context, app_name, app, AppPullImages(redeploy=True), job=job if app.custom_app else None,
            )
        finally:
            app = context.call_sync2(context.s.app.get_instance, app_name)
            upgrade_completed = app.upgrade_available is False or app.custom_app
            if upgrade_completed:
                # Pull may have succeeded but redeploy failed - refresh the app state here
                # so that the caller can update alerts based on it either way. Note that this
                # must not return, as a return inside `finally` discards an in-flight exception.
                context.middleware.send_event('app.query', 'CHANGED', id=app_name, fields=dump(app))

        if upgrade_completed:
            job.set_progress(100, 'App successfully upgraded and redeployed')
            return app

    job.set_progress(15, f'Retrieving versions for {app_name!r} app')
    versions_config = context.run_coroutine(get_versions(context, app, options.app_version))
    upgrade_version = versions_config['specified_version']

    job.set_progress(
        20, f'Validating {app_name!r} app upgrade to {upgrade_version["version"]!r} version'
    )
    host_path_mapping: dict[str, str | None] = {}
    if options.snapshot_hostpaths:
        host_path_mapping = context.run_coroutine(get_hostpaths_datasets(context, app_name))

    # In order for upgrade to complete, following must happen
    # 1) New version should be copied over to app config's dir
    # 2) Metadata should be updated to reflect new version
    # 3) Necessary config changes should be added like context and new user specified values
    # 4) New compose files should be rendered with the config changes
    # 5) Docker should be notified to recreate resources and to let upgrade to commence
    # 6) Update collective metadata config to reflect new version
    # 7) Finally create ix-volumes snapshot for rollback
    with upgrade_config(app_name, upgrade_version):
        config = upgrade_values(app, upgrade_version)
        user_values = options.values
        config.update(user_values)
        # Without new values the app keeps the paths that it already has. The check runs before the stop, so a
        # rejected upgrade leaves the app running.
        if user_values and not options.force_path_conflicts:
            verrors = ValidationErrors()
            context.call_sync2(
                context.s.filesystem.compatibility.validate_paths, verrors,
                question_host_paths(upgrade_version, config, False, app.config), 'app',
            )
            verrors.check()
        # Stop the app itself before we attempt to take snapshots
        context.call_sync2(context.s.app.stop, app_name).wait_sync()
        if options.snapshot_hostpaths:
            take_snapshot_of_hostpath(context, app, host_path_mapping)
        new_values = context.run_coroutine(normalize_and_validate_values(
            context, upgrade_version, config, False, get_installed_app_path(app_name),
            AppOptions(force_path_conflicts=True), app,
        ))
        new_values = add_context_to_values(
            app_name, new_values, upgrade_version['app_metadata'], upgrade=True, upgrade_metadata={
                'old_version_metadata': app.metadata,
                'new_version_metadata': upgrade_version['app_metadata'],
            }
        )
        update_app_config(app_name, upgrade_version['version'], new_values)

        job.set_progress(40, f'Configuration updated for {app_name!r}, upgrading app')

        if app_volume_ds := get_app_volume_ds(context, app_name):
            snap_name = f'{app_volume_ds}@{app_version(app)}'
            try:
                context.call_sync2(context.s.zfs.resource.snapshot.destroy_impl, ZFSResourceSnapshotDestroyArgsData(
                    path=snap_name,
                    recursive=True,
                    bypass=True,
                ))
            except InstanceNotFound:
                pass

            context.call_sync2(context.s.zfs.resource.snapshot.create_impl, ZFSResourceSnapshotCreateArgsData(
                dataset=app_volume_ds,
                name=app_version(app),
                recursive=True,
                bypass=True,
            ))

            job.set_progress(50, 'Created snapshot for upgrade')

    # An upgrade is not a CRUD action, so the path consumer hooks do not see it
    context.call_sync2(context.s.alert.alert_source_clear_run, 'PathUsedByMultipleServices')

    try:
        compose_action(
            app_name, upgrade_version['version'], 'up', force_recreate=True, remove_orphans=True, pull_images=True,
            progress_callback=band_progress(job, 50, 99), job=job,
        )
    finally:
        context.call_sync2(context.s.app.metadata_generate).wait_sync(raise_error=True)
        new_app_instance = context.call_sync2(context.s.app.get_instance, app_name)
        context.middleware.send_event(
            'app.query', 'CHANGED', id=app_name, fields=dump(new_app_instance),
        )

    job.set_progress(100, 'Upgraded app successfully')
    return new_app_instance


async def get_versions(context: ServiceContext, app: AppEntry, new_version: str) -> dict[str, Any]:
    metadata = app.metadata
    app_details = await context.call2(
        context.s.catalog.get_app_details, metadata['name'], CatalogAppVersionDetails(train=metadata['train'])
    )
    if new_version == 'latest':
        new_version = get_latest_version_from_app_versions(app_details.versions)

    if new_version not in app_details.versions:
        raise CallError(f'Unable to locate {new_version!r} version for {metadata["name"]!r} app')

    verrors = ValidationErrors()
    if Version(new_version) <= Version(app_version(app)):
        verrors.add('options.app_version', 'Upgrade version must be greater than current version')

    verrors.check()

    return {
        'specified_version': app_details.versions[new_version],
        'versions': app_details.versions,
        'latest_version': app_details.versions[get_latest_version_from_app_versions(app_details.versions)],
    }


def take_snapshot_of_hostpath(
    context: ServiceContext, app_info: AppEntry, host_path_mapping: dict[str, str | None]
) -> None:
    if not host_path_mapping:
        return

    logger.debug('Taking snapshots of host paths for %r app', app_info.name)

    for host_path, dataset in host_path_mapping.items():
        if not dataset:
            if host_path.startswith('/mnt/') is False:
                logger.debug(
                    "Skipping %r host path for %r app's snapshot as it is not under /mnt", host_path,
                    app_info.name
                )
            else:
                logger.debug(
                    "Skipping %r host path for %r app's snapshot as it is not a dataset", host_path,
                    app_info.name
                )

            continue

        snap_name = f'{dataset}@{get_upgrade_snap_name(app_info.name, app_version(app_info))}'
        if context.call_sync2(context.s.zfs.resource.snapshot.exists, snap_name):
            logger.debug('Snapshot %r already exists for %r app', snap_name, app_info.name)
            continue

        context.call_sync2(context.s.zfs.resource.snapshot.create_impl, ZFSResourceSnapshotCreateArgsData(
            dataset=dataset,
            name=get_upgrade_snap_name(app_info.name, app_version(app_info)),
            bypass=True,
        ))
        logger.debug('Created snapshot %r for %r app', snap_name, app_info.name)


def upgrade_values(app: AppEntry, upgrade_version: dict[str, Any]) -> dict[str, Any]:
    migration_file_paths, config = get_data_for_upgrade_values(app, upgrade_version)
    for migration_file_path in migration_file_paths:
        with tempfile.NamedTemporaryFile(mode='w+') as f:
            try:
                f.write(dump_yaml(config, default_flow_style=False))
            except yaml.YAMLError as e:
                raise CallError(f'Failed to dump config for {app.name}: {e}')

            f.flush()
            cp = subprocess.Popen([migration_file_path, f.name], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            stdout, stderr = cp.communicate()

        migration_file_basename = os.path.basename(migration_file_path)
        if cp.returncode == os.EX_CONFIG:
            # The migration refused the upgrade and stderr holds the reason for the user
            raise CallError(stderr.decode().strip(), errno.EOPNOTSUPP)
        if cp.returncode:
            raise CallError(f'Failed to execute {migration_file_basename!r} migration: {stderr.decode()}')

        if stdout:
            try:
                config = safe_yaml_load(stdout.decode())
            except yaml.YAMLError as e:
                raise CallError(f'{migration_file_basename!r} migration file returned invalid YAML: {e}')

    return config


def get_data_for_upgrade_values(app: AppEntry, upgrade_version: dict[str, Any]) -> tuple[list[str], dict[str, Any]]:
    current_version = app_version(app)
    target_version = upgrade_version['version']
    migration_files_path = get_migration_scripts(app.name, current_version, target_version)
    config = get_current_app_config(app.name, current_version)
    file_paths = []

    if migration_files_path['error']:
        raise CallError(f'Failed to apply migrations: {migration_files_path["error"]}')
    else:
        errors = []
        for migration_file in migration_files_path['migration_files']:
            if migration_file['error']:
                errors.append(migration_file['error'])
            else:
                file_paths.append(migration_file['migration_file'])

        if errors:
            errors_str = '\n'.join(errors)
            raise CallError(f'Failed to upgrade because of following migration file(s) error(s):\n{errors_str}')

    return file_paths, config


async def update_app_upgrade_alert(context: ServiceContext) -> None:
    """
    Deletes existing app update alerts and creates a single consolidated alert
    if any apps have updates available.
    """
    if not await context.call2(context.s.catalog.train_data_available):
        # With no catalog data every app reports no upgrade available, which reads as evidence that
        # nothing needs updating. Abstain rather than clear a valid alert on the strength of that.
        return

    # Get all apps with updates
    # We only raise alerts in 3 cases:
    # 1) registry digest of an image tag used by a custom app or ix-app differs from the local one
    #    (same tag, new digest, upgrading pulls the new digest)
    # 2) app version changed (not for ix-app, whose app version follows its catalog version)
    # 3) major/minor version change of catalog app version (ignore patch)
    apps_with_updates = []
    for app in await context.call2(context.s.app.query, [['upgrade_available', '=', True]]):
        is_ix_app = app.metadata.get('name') == IX_APP_NAME
        # Case 1: Digest update for a custom app or ix-app. A custom app has no catalog version, so this is
        # its only kind of update. An ix-app can also have a template update, which falls through to the
        # version checks below when it has no image update.
        if app.image_updates_available and (app.custom_app or is_ix_app):
            apps_with_updates.append(app.id)
            continue

        latest_app_version = app.latest_app_version
        current_app_version = app.metadata.get('app_version')
        latest_version = app.latest_version
        current_version = app.version

        # Case 2: App version changed. 
        # Skip ix-app from checking its app_version, as this is always synced
        # with its version due to not having an actual image to track.
        # Leave those to case 3 like any other catalog app.
        if (
            not is_ix_app and latest_app_version and current_app_version
            and latest_app_version != current_app_version
        ):
            apps_with_updates.append(app.id)
            continue

        # Case 3: Major/minor catalog version change (ignore patch)
        if latest_version and current_version:
            with contextlib.suppress(InvalidVersion):
                latest_v = Version(latest_version)
                current_v = Version(current_version)
                if (latest_v.major, latest_v.minor) != (current_v.major, current_v.minor):
                    apps_with_updates.append(app.id)

    # Avoid re-firing the same alert on every catalog sync
    new_apps = set(apps_with_updates)
    try:
        cached_apps = set(await context.middleware.call('cache.get', APP_UPGRADE_ALERT_CACHE_KEY))
    except KeyError:
        cached_apps = None

    if new_apps == cached_apps:
        if not new_apps:
            # We would like to be certain that we clear any alert if there are no new_apps to
            # avoid any edge case still leaving out the alert
            await context.call2(context.s.alert.oneshot_delete, 'AppUpdate', None)
        return

    # Delete all existing AppUpdate alerts
    await context.call2(context.s.alert.oneshot_delete, 'AppUpdate', None)

    # Create single alert if updates exist
    if apps_with_updates:
        count = len(apps_with_updates)
        await context.call2(context.s.alert.oneshot_create, AppUpdateAlert(
            count=count,
            plural='s' if count != 1 else '',
            apps=', '.join(apps_with_updates),
        ))

    await context.middleware.call('cache.put', APP_UPGRADE_ALERT_CACHE_KEY, new_apps, 86400)


async def clear_upgrade_alerts_for_all(context: ServiceContext) -> None:
    await context.call2(context.s.alert.oneshot_delete, 'AppUpdate', None)
    await context.middleware.call('cache.pop', APP_UPGRADE_ALERT_CACHE_KEY)
