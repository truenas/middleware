from __future__ import annotations

from typing import TYPE_CHECKING, Literal

from truenas_pymetrics.collectors import COLLECTORS
from truenas_pymetrics.exporters import ExporterConfig, GraphiteConfig

from middlewared.api import api_method
from middlewared.api.base import dump, updated
from middlewared.api.current import (
    MetricsExportersCreate,
    MetricsExportersCreateArgs,
    MetricsExportersCreateResult,
    MetricsExportersDeleteArgs,
    MetricsExportersDeleteResult,
    MetricsExportersEntry,
    MetricsExportersUpdate,
    MetricsExportersUpdateArgs,
    MetricsExportersUpdateResult,
)
from middlewared.service import CRUDServicePart, GenericCRUDService, ValidationErrors
import middlewared.sqlalchemy as sa

from .daemon import restart_daemon

if TYPE_CHECKING:
    from middlewared.main import Middleware

__all__ = ("MetricsExportersService", "exporter_config")


class MetricsExporterModel(sa.Model):
    __tablename__ = "metrics_exporters"

    id = sa.Column(sa.Integer(), primary_key=True)
    name = sa.Column(sa.String())
    enabled = sa.Column(sa.Boolean())
    interval = sa.Column(sa.Integer())
    collectors = sa.Column(sa.JSON(list))
    attributes = sa.Column(sa.JSON(dict, encrypted=True))


def exporter_config(exporter: MetricsExportersEntry) -> ExporterConfig:
    """Return the settings of an exporter as the daemon needs them."""
    return GraphiteConfig(
        name=exporter.name,
        interval=exporter.interval,
        collectors=tuple(exporter.collectors),
        host=exporter.attributes.host,
        port=exporter.attributes.port,
        prefix=exporter.attributes.prefix,
        namespace=exporter.attributes.namespace,
    )


class MetricsExportersServicePart(CRUDServicePart[MetricsExportersEntry]):
    _datastore = "metrics.exporters"
    _datastore_sql_filters = frozenset(("id", "name", "enabled"))
    _entry = MetricsExportersEntry

    async def do_create(self, data: MetricsExportersCreate) -> MetricsExportersEntry:
        await self.validate("metrics_exporter_create", data)
        exporter = await self._create(dump(data))
        if exporter.enabled:
            await restart_daemon(self)
        return exporter

    async def do_update(self, id_: int, data: MetricsExportersUpdate) -> MetricsExportersEntry:
        old = await self.get_instance(id_)
        new = updated(old, data)
        if new == old:
            return old
        await self.validate("metrics_exporter_update", new, id_)
        exporter = await self._update(id_, dump(new, exclude={"id"}))
        if old.enabled or new.enabled:
            await restart_daemon(self)
        return exporter

    async def do_delete(self, id_: int) -> None:
        exporter = await self.get_instance(id_)
        await self._delete(id_)
        if exporter.enabled:
            await restart_daemon(self)

    async def validate(self, schema: str, data: MetricsExportersEntry, id_: int | None = None) -> None:
        verrors = ValidationErrors()
        await self._ensure_unique(verrors, schema, "name", data.name, id_)
        if unknown := sorted(set(data.collectors) - {collector.name for collector in COLLECTORS}):
            verrors.add(f"{schema}.collectors", f"There is no collector {', '.join(unknown)}")
        verrors.check()


class MetricsExportersService(GenericCRUDService[MetricsExportersEntry]):
    class Config:
        namespace = "metrics.exporters"
        cli_namespace = "system.metrics.exporters"
        entry = MetricsExportersEntry
        generic = True
        role_prefix = "METRICS"

    def __init__(self, middleware: Middleware) -> None:
        super().__init__(middleware)
        self._svc_part = MetricsExportersServicePart(self.context)

    @api_method(MetricsExportersCreateArgs, MetricsExportersCreateResult, check_annotations=True)
    async def do_create(self, data: MetricsExportersCreate) -> MetricsExportersEntry:
        """
        Send the metrics to another system, such as a Graphite server.

        The values are the same as the ones of :method:`metrics.query`. A field of the kind ``total`` is a count that
        only goes up until the kernel starts it again, so the other system must calculate the rates. The entity in the
        path of a metric is its key and not its name, because the name of a disk can change at each boot. Only a pool
        has its name there.

        While the server does not answer, the last 10 batches wait for it. After a start of the metrics service or a
        failover, the first totals are not sent, so that the other system shows a gap and not a wrong rate.

        Each change of an exporter that is enabled restarts the metrics service.
        """
        return await self._svc_part.do_create(data)

    @api_method(MetricsExportersUpdateArgs, MetricsExportersUpdateResult, check_annotations=True)
    async def do_update(self, id_: int, data: MetricsExportersUpdate) -> MetricsExportersEntry:
        """
        Change the exporter with this ``id``.
        """
        return await self._svc_part.do_update(id_, data)

    @api_method(MetricsExportersDeleteArgs, MetricsExportersDeleteResult, check_annotations=True)
    async def do_delete(self, id_: int) -> Literal[True]:
        """
        Delete the exporter with this ``id``.
        """
        await self._svc_part.do_delete(id_)
        return True
