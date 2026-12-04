from unittest.mock import AsyncMock, Mock, patch

import pytest

from middlewared.plugins.apps_images.update_alerts import ContainerImagesService
from middlewared.pytest.unit.middleware import Middleware

OLD = "sha256:" + "a" * 64
NEW = "sha256:" + "b" * 64


def image(tag, local_digest):
    """Stands in for an `app.image.query` entry pulled at `local_digest`."""
    repo = tag.rsplit(":", 1)[0]
    return {"repo_tags": [tag], "repo_digests": [f"{repo}@{local_digest}"], "dangling": False}


def make_middleware(images):
    middleware = Middleware()
    middleware["app.image.query"] = Mock(return_value=images)
    middleware["app.registry.query"] = Mock(return_value=[])
    middleware["app.check_upgrade_alerts"] = AsyncMock()
    return middleware


def registry(digests):
    """Stubs the registry so that each image (by name) is served at the digest given for it."""

    async def get_repo_digest(self, registry, image, tag, auth=None):
        return [digests[image.rsplit("/", 1)[-1]]]

    return patch.object(ContainerImagesService, "_get_repo_digest", get_repo_digest)


def alert_refreshes(middleware):
    return middleware["app.check_upgrade_alerts"].await_count


@pytest.fixture(autouse=True)
def image_cache():
    with patch.dict(ContainerImagesService.IMAGE_CACHE, clear=True):
        yield ContainerImagesService.IMAGE_CACHE


@pytest.mark.asyncio
async def test_new_digest_on_registry_refreshes_alert(image_cache):
    middleware = make_middleware([image("nginx:1.27", OLD)])

    with registry({"nginx": NEW}):
        await ContainerImagesService(middleware).check_update()

    assert image_cache["nginx:1.27"] is True
    assert alert_refreshes(middleware) == 1


@pytest.mark.asyncio
async def test_pulled_new_digest_refreshes_alert(image_cache):
    """The update was flagged earlier and the user has since pulled it, so the alert must drop the app."""
    image_cache["nginx:1.27"] = True
    middleware = make_middleware([image("nginx:1.27", NEW)])

    with registry({"nginx": NEW}):
        await ContainerImagesService(middleware).check_update()

    assert image_cache["nginx:1.27"] is False
    assert alert_refreshes(middleware) == 1


@pytest.mark.asyncio
async def test_second_image_getting_new_digest_refreshes_alert(image_cache):
    image_cache["nginx:1.27"] = True
    middleware = make_middleware([image("nginx:1.27", OLD), image("redis:7", OLD)])

    with registry({"nginx": NEW, "redis": NEW}):
        await ContainerImagesService(middleware).check_update()

    assert alert_refreshes(middleware) == 1


@pytest.mark.asyncio
async def test_digests_matching_on_first_sweep_does_not_refresh_alert():
    middleware = make_middleware([image("nginx:1.27", OLD)])

    with registry({"nginx": OLD}):
        await ContainerImagesService(middleware).check_update()

    assert alert_refreshes(middleware) == 0


@pytest.mark.asyncio
async def test_already_flagged_digest_does_not_refresh_alert(image_cache):
    image_cache["nginx:1.27"] = True
    middleware = make_middleware([image("nginx:1.27", OLD)])

    with registry({"nginx": NEW}):
        await ContainerImagesService(middleware).check_update()

    assert alert_refreshes(middleware) == 0


@pytest.mark.asyncio
async def test_alert_refresh_failure_does_not_escape():
    middleware = make_middleware([image("nginx:1.27", OLD)])
    middleware["app.check_upgrade_alerts"] = AsyncMock(side_effect=RuntimeError("boom"))

    with registry({"nginx": NEW}):
        await ContainerImagesService(middleware).check_update()
