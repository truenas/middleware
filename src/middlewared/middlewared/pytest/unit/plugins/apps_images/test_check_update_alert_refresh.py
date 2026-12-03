from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from middlewared.plugins.apps_images import update_alerts
from middlewared.plugins.apps_images.client import ContainerRegistryClientMixin

OLD = "sha256:" + "a" * 64
NEW = "sha256:" + "b" * 64


def image(tag, local_digest):
    """Stands in for an `app.image.query` entry pulled at `local_digest`."""
    repo = tag.rsplit(":", 1)[0]
    return SimpleNamespace(repo_tags=[tag], repo_digests=[f"{repo}@{local_digest}"], dangling=False)


def make_context(images):
    context = MagicMock()

    async def call2(f, *args, **kwargs):
        if f is context.s.app.image.query:
            return images
        if f is context.s.app.registry.query:
            return []
        return None

    context.call2 = AsyncMock(side_effect=call2)
    return context


def registry(digests):
    """Stubs the registry so that each image (by name) is served at the digest given for it."""

    async def get_repo_digest(self, registry, image, tag, auth=None):
        return [digests[image.rsplit("/", 1)[-1]]]

    return patch.object(ContainerRegistryClientMixin, "_get_repo_digest", get_repo_digest)


def alert_refreshes(context):
    return [c for c in context.call2.call_args_list if c.args[0] is context.s.app.check_upgrade_alerts]


@pytest.fixture(autouse=True)
def image_cache():
    with patch.dict(update_alerts.IMAGE_CACHE, clear=True):
        yield update_alerts.IMAGE_CACHE


@pytest.mark.asyncio
async def test_new_digest_on_registry_refreshes_alert(image_cache):
    context = make_context([image("nginx:1.27", OLD)])

    with registry({"nginx": NEW}):
        await update_alerts.check_update_impl(context)

    assert image_cache["nginx:1.27"] is True
    assert len(alert_refreshes(context)) == 1


@pytest.mark.asyncio
async def test_pulled_new_digest_refreshes_alert(image_cache):
    """The update was flagged earlier and the user has since pulled it, so the alert must drop the app."""
    image_cache["nginx:1.27"] = True
    context = make_context([image("nginx:1.27", NEW)])

    with registry({"nginx": NEW}):
        await update_alerts.check_update_impl(context)

    assert image_cache["nginx:1.27"] is False
    assert len(alert_refreshes(context)) == 1


@pytest.mark.asyncio
async def test_second_image_getting_new_digest_refreshes_alert(image_cache):
    image_cache["nginx:1.27"] = True
    context = make_context([image("nginx:1.27", OLD), image("redis:7", OLD)])

    with registry({"nginx": NEW, "redis": NEW}):
        await update_alerts.check_update_impl(context)

    assert len(alert_refreshes(context)) == 1


@pytest.mark.asyncio
async def test_digests_matching_on_first_sweep_does_not_refresh_alert():
    context = make_context([image("nginx:1.27", OLD)])

    with registry({"nginx": OLD}):
        await update_alerts.check_update_impl(context)

    assert alert_refreshes(context) == []


@pytest.mark.asyncio
async def test_already_flagged_digest_does_not_refresh_alert(image_cache):
    image_cache["nginx:1.27"] = True
    context = make_context([image("nginx:1.27", OLD)])

    with registry({"nginx": NEW}):
        await update_alerts.check_update_impl(context)

    assert alert_refreshes(context) == []


@pytest.mark.asyncio
async def test_alert_refresh_failure_does_not_escape():
    context = make_context([image("nginx:1.27", OLD)])
    original = context.call2.side_effect

    async def call2(f, *args, **kwargs):
        if f is context.s.app.check_upgrade_alerts:
            raise RuntimeError("boom")
        return await original(f, *args, **kwargs)

    context.call2.side_effect = call2
    with registry({"nginx": NEW}):
        await update_alerts.check_update_impl(context)
