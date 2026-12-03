from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from middlewared.plugins.apps.upgrade import update_app_upgrade_alert


def make_context(train_data_available, apps=()):
    context = MagicMock()

    async def call2(f, *args, **kwargs):
        if f is context.s.catalog.train_data_available:
            return train_data_available
        if f is context.s.app.query:
            return list(apps)
        return None

    context.call2 = AsyncMock(side_effect=call2)

    async def call(method, *args):
        if method == "cache.get":
            raise KeyError(args[0])
        return None

    context.middleware.call = AsyncMock(side_effect=call)
    return context


def call2_args(context, target):
    return [call.args[1:] for call in context.call2.call_args_list if call.args[0] is target]


@pytest.mark.asyncio
async def test_unavailable_train_data_abstains_from_deciding():
    context = make_context(train_data_available=False)

    await update_app_upgrade_alert(context)

    assert [call.args[0] for call in context.call2.call_args_list] == [context.s.catalog.train_data_available]
    context.middleware.call.assert_not_awaited()


@pytest.mark.asyncio
async def test_available_train_data_with_no_apps_clears_the_alert():
    context = make_context(train_data_available=True)

    await update_app_upgrade_alert(context)

    assert call2_args(context, context.s.alert.oneshot_delete) == [("AppUpdate", None)]
    assert call2_args(context, context.s.alert.oneshot_create) == []



def app_entry(**overrides):
    """Stands in for an `app.query` entry with an upgrade available and nothing else set.

    A `SimpleNamespace` rather than a `MagicMock`, so that a field a test leaves alone reads as unset
    instead of as a truthy mock.
    """
    app = SimpleNamespace(
        id="app",
        custom_app=False,
        metadata={},
        image_updates_available=False,
        version=None,
        latest_version=None,
        latest_app_version=None,
    )
    for key, value in overrides.items():
        setattr(app, key, value)
    return app


def created_alert_apps(context):
    created = call2_args(context, context.s.alert.oneshot_create)
    assert len(created) == 1
    return created[0][0].apps


@pytest.mark.asyncio
async def test_custom_app_image_update_raises_alert():
    context = make_context(True, [app_entry(id="custom-nginx", custom_app=True, image_updates_available=True)])

    await update_app_upgrade_alert(context)

    assert created_alert_apps(context) == "custom-nginx"


@pytest.mark.asyncio
async def test_ix_app_image_update_raises_alert():
    context = make_context(True, [app_entry(
        id="myapp", metadata={"name": "ix-app"}, image_updates_available=True,
        version="1.0.0", latest_version="1.0.0",
    )])

    await update_app_upgrade_alert(context)

    assert created_alert_apps(context) == "myapp"


@pytest.mark.asyncio
async def test_ix_app_template_update_without_image_update_raises_alert():
    context = make_context(True, [app_entry(
        id="myapp", metadata={"name": "ix-app", "app_version": "1.2.3"},
        version="1.2.3", latest_version="1.3.0", latest_app_version="1.3.0",
    )])

    await update_app_upgrade_alert(context)

    assert created_alert_apps(context) == "myapp"


@pytest.mark.asyncio
async def test_ix_app_template_patch_update_without_image_update_does_not_raise_alert():
    """An ix-app's app version follows its catalog version, so a patch bump changes both and must still be
    ignored like for any other catalog app."""
    context = make_context(True, [app_entry(
        id="myapp", metadata={"name": "ix-app", "app_version": "1.2.3"},
        version="1.2.3", latest_version="1.2.4", latest_app_version="1.2.4",
    )])

    await update_app_upgrade_alert(context)

    assert call2_args(context, context.s.alert.oneshot_create) == []


@pytest.mark.asyncio
async def test_catalog_app_image_update_alone_does_not_raise_alert():
    """A catalog app's images only change with a catalog version bump, so a new digest on its tag is not
    something the user can act on through an upgrade."""
    context = make_context(True, [app_entry(
        id="jellyfin", metadata={"name": "jellyfin", "app_version": "10.9.0"}, image_updates_available=True,
        version="1.2.3", latest_version="1.2.4", latest_app_version="10.9.0",
    )])

    await update_app_upgrade_alert(context)

    assert call2_args(context, context.s.alert.oneshot_create) == []


@pytest.mark.asyncio
async def test_catalog_app_version_change_still_raises_alert():
    context = make_context(True, [app_entry(
        id="jellyfin", metadata={"name": "jellyfin", "app_version": "10.9.0"},
        version="1.2.3", latest_version="1.3.0", latest_app_version="10.9.0",
    )])

    await update_app_upgrade_alert(context)

    assert created_alert_apps(context) == "jellyfin"


@pytest.mark.asyncio
async def test_catalog_app_version_change_on_patch_bump_still_raises_alert():
    context = make_context(True, [app_entry(
        id="jellyfin", metadata={"name": "jellyfin", "app_version": "10.9.0"},
        version="1.2.3", latest_version="1.2.4", latest_app_version="10.9.1",
    )])

    await update_app_upgrade_alert(context)

    assert created_alert_apps(context) == "jellyfin"
