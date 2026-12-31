from __future__ import annotations

from typing import Any

from middlewared.api.base.jsonschema import get_json_schema
from middlewared.api.current import (
    GraphiteExporter,
    MetricsExportersCreate,
    MetricsExportersUpdate,
    MetricsGraphiteExporter,
    ReportingExporterSchema,
    ReportingExporterUpdate,
    ReportingExportsCreate,
    ReportingExportsEntry,
)
from middlewared.service import CRUDServicePart, ValidationErrors


def metrics_attributes(attributes: GraphiteExporter) -> MetricsGraphiteExporter:
    """Return the settings that `metrics.exporters` has. The other ones belong to netdata and have no effect."""
    return MetricsGraphiteExporter(
        type="GRAPHITE",
        host=attributes.destination_ip,
        port=attributes.destination_port,
        prefix=attributes.prefix,
        namespace=attributes.namespace,
    )


class ReportingExportsServicePart(CRUDServicePart[ReportingExportsEntry]):
    """The exporters of `metrics.exporters` with the names that their settings had with netdata."""

    _datastore = "metrics.exporters"
    _datastore_sql_filters = frozenset(("id", "name", "enabled"))
    _entry = ReportingExportsEntry

    def extend(self, data: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        attributes = data["attributes"]
        if not attributes:
            # They cannot be decrypted. `query` then leaves out the row, as the one of `metrics.exporters` does.
            return data
        return ReportingExportsEntry(
            id=data["id"],
            name=data["name"],
            enabled=data["enabled"],
            attributes=GraphiteExporter(
                exporter_type="GRAPHITE",
                destination_ip=attributes["host"],
                destination_port=attributes["port"],
                prefix=attributes["prefix"],
                namespace=attributes["namespace"],
            ),
        ).model_dump()

    async def do_create(self, data: ReportingExportsCreate) -> ReportingExportsEntry:
        await self.validate("reporting_exporter_create", data)
        exporter = await self.call2(
            self.s.metrics.exporters.create,
            MetricsExportersCreate(
                name=data.name,
                enabled=data.enabled,
                attributes=metrics_attributes(data.attributes),
            ),
        )
        return await self.get_instance(exporter.id)

    async def do_update(self, id_: int, data: ReportingExporterUpdate) -> ReportingExportsEntry:
        new = (await self.get_instance(id_)).updated(data)
        await self.validate("reporting_exporter_update", new, id_)
        await self.call2(
            self.s.metrics.exporters.update,
            id_,
            MetricsExportersUpdate(
                name=new.name,
                enabled=new.enabled,
                attributes=metrics_attributes(new.attributes),
            ),
        )
        return await self.get_instance(id_)

    async def do_delete(self, id_: int) -> None:
        await self.get_instance(id_)
        await self.call2(self.s.metrics.exporters.delete, id_)

    def exporter_schemas(self) -> list[ReportingExporterSchema]:
        return [
            ReportingExporterSchema.model_validate({"schema": get_json_schema(GraphiteExporter), "key": "GRAPHITE"})
        ]

    async def validate(self, schema: str, data: ReportingExportsEntry, id_: int | None = None) -> None:
        verrors = ValidationErrors()
        if not data.name:
            verrors.add(f"{schema}.name", "The exporter must have a name")
        await self._ensure_unique(verrors, schema, "name", data.name, id_)
        verrors.check()
