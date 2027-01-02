from __future__ import annotations

import typing

from truenas_pylicensed.features import LicenseFeature

from middlewared.api.base import updated
from middlewared.api.current import CatalogEntry, CatalogUpdate
from middlewared.plugins.docker.state_utils import catalog_ds_path
from middlewared.service import ConfigServicePart, ValidationErrors
import middlewared.sqlalchemy as sa

from .state import dataset_mounted
from .utils import OFFICIAL_ENTERPRISE_TRAIN, OFFICIAL_LABEL, TMP_IX_APPS_CATALOGS

if typing.TYPE_CHECKING:
    from middlewared.main import Middleware


class CatalogModel(sa.Model):
    __tablename__ = 'services_catalog'

    label = sa.Column(sa.String(255), nullable=False, unique=True, primary_key=True)
    preferred_trains = sa.Column(sa.JSON(list))


class CatalogConfigPart(ConfigServicePart[CatalogEntry]):
    _datastore = 'services.catalog'
    _entry = CatalogEntry

    async def extend(self, data: dict[str, typing.Any]) -> dict[str, typing.Any]:
        if await dataset_mounted(self):
            catalog_dir = catalog_ds_path()
        else:
            catalog_dir = TMP_IX_APPS_CATALOGS

        data.update({
            'id': data['label'],
            'location': catalog_dir,
        })
        return data

    async def do_update(self, data: CatalogUpdate) -> CatalogEntry:
        old = await self.config()
        new = updated(old, data)

        verrors = ValidationErrors()
        if not new.preferred_trains:
            verrors.add(
                'catalog_update.preferred_trains',
                'At least 1 preferred train must be specified.'
            )
        if OFFICIAL_ENTERPRISE_TRAIN not in new.preferred_trains:
            entitlement = await self.call2(self.s.truenas.entitlements.check, LicenseFeature.CATALOG_ENTERPRISE_TRAIN)
            if entitlement.entitled:
                verrors.add(
                    'catalog_update.preferred_trains',
                    f'Enterprise systems must at least have {OFFICIAL_ENTERPRISE_TRAIN!r} train enabled'
                )

        verrors.check()

        await self.middleware.call(
            'datastore.update',
            self._datastore,
            OFFICIAL_LABEL,
            {'preferred_trains': new.preferred_trains},
        )

        return await self.config()

    async def update_train_for_enterprise(self) -> None:
        catalog = await self.config()
        entitlement = await self.call2(self.s.truenas.entitlements.check, LicenseFeature.CATALOG_ENTERPRISE_TRAIN)
        if entitlement.entitled:
            preferred_trains = []
            # Logic coming from here
            # https://github.com/truenas/middleware/blob/e7f2b29b6ff8fadcc9fdd8d7f104cbbf5172fc5a/src/middlewared
            # /middlewared/plugins/catalogs_linux/update.py#L341
            can_have_multiple_trains = not await self.middleware.call('system.is_ha_capable')
            if OFFICIAL_ENTERPRISE_TRAIN not in catalog.preferred_trains and can_have_multiple_trains:
                preferred_trains = catalog.preferred_trains + [OFFICIAL_ENTERPRISE_TRAIN]
            elif not can_have_multiple_trains:
                preferred_trains = [OFFICIAL_ENTERPRISE_TRAIN]

            if preferred_trains:
                await self.middleware.call(
                    'datastore.update', self._datastore, OFFICIAL_LABEL, {
                        'preferred_trains': preferred_trains,
                    },
                )


async def enterprise_train_update(middleware: Middleware, *args: typing.Any, **kwargs: typing.Any) -> None:
    await middleware.call2(middleware.services.catalog.update_train_for_enterprise)


async def setup(middleware: Middleware) -> None:
    middleware.register_hook('system.post_license_update', enterprise_train_update)
