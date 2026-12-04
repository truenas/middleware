import contextlib
import logging
from collections import defaultdict

from middlewared.service import CallError, Service

from .client import ContainerRegistryClientMixin
from .utils import get_normalized_auth_config, normalize_reference


logger = logging.getLogger('docker_image')


def _tags_with_updates(image_cache):
    return {tag for tag, update_available in image_cache.items() if update_available}


class ContainerImagesService(Service, ContainerRegistryClientMixin):

    class Config:
        namespace = 'app.image.op'
        private = True

    IMAGE_CACHE = defaultdict(lambda: False)

    async def get_update_cache(self, normalized=False):
        return {
            normalize_reference(i)['complete_tag']: v for i, v in self.IMAGE_CACHE.items()
        } if normalized else self.IMAGE_CACHE

    def normalize_reference(self, reference: str) -> dict:
        return normalize_reference(reference=reference)

    async def check_update(self):
        images = await self.middleware.call('app.image.query')
        # Query stored Docker Registries once per cycle and key them by URI so the
        # per-tag credential lookup can match the registry hosting each image.
        app_registries = {
            registry['uri']: registry for registry in await self.middleware.call('app.registry.query')
        }
        previous = _tags_with_updates(self.IMAGE_CACHE)
        for image in images:
            for tag in image['repo_tags']:
                try:
                    await self.check_update_for_image(tag, image, app_registries)
                except CallError as e:
                    logger.error(str(e))
                except Exception:
                    # A single misbehaving image/registry must not abort the whole sweep
                    # (and surface as an unretrieved task exception); log and move on.
                    logger.error('Failed to check for image update for %r', tag, exc_info=True)

        # Catalog sync refreshes the AppUpdate alert before this check has run, so refresh it
        # again if this check found new image updates or cleared old ones.
        if _tags_with_updates(self.IMAGE_CACHE) != previous:
            try:
                await self.middleware.call('app.check_upgrade_alerts')
            except Exception:
                logger.error('AppUpdate: failed to refresh alert after image update check', exc_info=True)

    async def retrieve_digest(self, reference: str):
        repo_digests = []
        parsed_reference = self.normalize_reference(reference=reference)
        with contextlib.suppress(CallError):
            repo_digests = await self._get_repo_digest(
                parsed_reference['registry'],
                parsed_reference['image'],
                parsed_reference['tag'],
            )

        return repo_digests

    async def check_update_for_image(self, tag, image_details, app_registries=None):
        if app_registries is None:
            app_registries = {
                registry['uri']: registry for registry in await self.middleware.call('app.registry.query')
            }
        if not image_details['dangling']:
            parsed_reference = self.normalize_reference(tag)
            # Without per-registry auth the manifest call hits the public/anonymous code
            # path; for private repos (e.g. ghcr.io) that yields a token with no read scope,
            # the retry 401s, and no update is ever detected. When credentials are configured
            # we forward them as the aiohttp BasicAuth(**auth) kwargs shape the client expects.
            auth = None
            if creds := get_normalized_auth_config(app_registries, tag):
                auth = {'login': creds['username'], 'password': creds['password']}
            self.IMAGE_CACHE[tag] = await self.compare_id_digests(
                image_details,
                parsed_reference['registry'],
                parsed_reference['image'],
                parsed_reference['tag'],
                auth,
            )

    async def clear_update_flag_for_tag(self, tag):
        self.IMAGE_CACHE[tag] = False

    async def compare_id_digests(self, image_details, registry, image_str, tag_str, auth=None):
        """
        Returns whether an update is available for an image.
        """
        digest = await self._get_repo_digest(registry, image_str, tag_str, auth=auth)
        return not any(
            digest.split('@', 1)[-1] == upstream_digest
            for upstream_digest in digest
            for digest in image_details['repo_digests']
        ) if image_details['repo_digests'] else False

    async def remove_from_cache(self, image):
        for tag in image['repo_tags']:
            self.IMAGE_CACHE.pop(tag, None)
