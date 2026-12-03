from unittest.mock import AsyncMock, Mock

import pytest

from middlewared.plugins.apps.upgrade import AppService
from middlewared.pytest.unit.middleware import Middleware


def app_entry(**overrides):
    """Stands in for an `app.query` entry with an upgrade available and nothing else set."""
    return {
        "id": "app",
        "custom_app": False,
        "metadata": {},
        "image_updates_available": False,
        "version": None,
        "latest_version": None,
        "latest_app_version": None,
    } | overrides


def make_middleware(apps):
    middleware = Middleware()
    middleware["app.query"] = Mock(return_value=list(apps))
    middleware["alert.oneshot_delete"] = AsyncMock()
    middleware["alert.oneshot_create"] = AsyncMock()
    return middleware


def created_alert_apps(middleware):
    middleware["alert.oneshot_create"].assert_awaited_once()
    klass, args = middleware["alert.oneshot_create"].await_args.args
    assert klass == "AppUpdate"
    return args["apps"]


def alert_created(middleware):
    return middleware["alert.oneshot_create"].await_count > 0


@pytest.mark.asyncio
async def test_custom_app_image_update_raises_alert():
    middleware = make_middleware([app_entry(id="custom-nginx", custom_app=True, image_updates_available=True)])

    await AppService(middleware).update_app_upgrade_alert()

    assert created_alert_apps(middleware) == ["custom-nginx"]


@pytest.mark.asyncio
async def test_ix_app_image_update_raises_alert():
    middleware = make_middleware(
        [
            app_entry(
                id="myapp",
                metadata={"name": "ix-app"},
                image_updates_available=True,
                version="1.0.0",
                latest_version="1.0.0",
            )
        ]
    )

    await AppService(middleware).update_app_upgrade_alert()

    assert created_alert_apps(middleware) == ["myapp"]


@pytest.mark.asyncio
async def test_ix_app_template_update_without_image_update_raises_alert():
    middleware = make_middleware(
        [
            app_entry(
                id="myapp",
                metadata={"name": "ix-app", "app_version": "1.2.3"},
                version="1.2.3",
                latest_version="1.3.0",
                latest_app_version="1.3.0",
            )
        ]
    )

    await AppService(middleware).update_app_upgrade_alert()

    assert created_alert_apps(middleware) == ["myapp"]


@pytest.mark.asyncio
async def test_ix_app_template_patch_update_without_image_update_does_not_raise_alert():
    """An ix-app's app version follows its catalog version, so a patch bump changes both and must still be
    ignored like for any other catalog app."""
    middleware = make_middleware(
        [
            app_entry(
                id="myapp",
                metadata={"name": "ix-app", "app_version": "1.2.3"},
                version="1.2.3",
                latest_version="1.2.4",
                latest_app_version="1.2.4",
            )
        ]
    )

    await AppService(middleware).update_app_upgrade_alert()

    assert not alert_created(middleware)


@pytest.mark.asyncio
async def test_catalog_app_image_update_alone_does_not_raise_alert():
    """A catalog app's images only change with a catalog version bump, so a new digest on its tag is not
    something the user can act on through an upgrade."""
    middleware = make_middleware(
        [
            app_entry(
                id="jellyfin",
                metadata={"name": "jellyfin", "app_version": "10.9.0"},
                image_updates_available=True,
                version="1.2.3",
                latest_version="1.2.4",
                latest_app_version="10.9.0",
            )
        ]
    )

    await AppService(middleware).update_app_upgrade_alert()

    assert not alert_created(middleware)


@pytest.mark.asyncio
async def test_catalog_app_version_change_still_raises_alert():
    middleware = make_middleware(
        [
            app_entry(
                id="jellyfin",
                metadata={"name": "jellyfin", "app_version": "10.9.0"},
                version="1.2.3",
                latest_version="1.3.0",
                latest_app_version="10.9.0",
            )
        ]
    )

    await AppService(middleware).update_app_upgrade_alert()

    assert created_alert_apps(middleware) == ["jellyfin"]


@pytest.mark.asyncio
async def test_catalog_app_version_change_on_patch_bump_still_raises_alert():
    middleware = make_middleware(
        [
            app_entry(
                id="jellyfin",
                metadata={"name": "jellyfin", "app_version": "10.9.0"},
                version="1.2.3",
                latest_version="1.2.4",
                latest_app_version="10.9.1",
            )
        ]
    )

    await AppService(middleware).update_app_upgrade_alert()

    assert created_alert_apps(middleware) == ["jellyfin"]
