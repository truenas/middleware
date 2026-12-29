from __future__ import annotations

import typing

from middlewared.api import api_method
from middlewared.api.current import (
    GraphIdentifier,
    QueryOptions,
    ReportingEntry,
    ReportingGetDataArgs,
    ReportingGetDataResponse,
    ReportingGetDataResult,
    ReportingGraphArgs,
    ReportingGraphResult,
    ReportingGraphsItem,
    ReportingNetdataGetDataArgs,
    ReportingNetdataGetDataResult,
    ReportingNetdataGraphArgs,
    ReportingNetdataGraphResult,
    ReportingNetdataGraphsItem,
    ReportingQuery,
    ReportingUpdate,
    ReportingUpdateArgs,
    ReportingUpdateResult,
)
from middlewared.plugins.metrics.names import CurrentDisks
from middlewared.service import GenericConfigService, filterable_api_method, private

from .config import ReportingConfigServicePart
from .cpu_temps import cpu_temperatures as _cpu_temperatures
from .export import ReportingExportsService
from .graphs import disk_identifier, list_graphs, to_entries, wanted_graphs
from .graphs import get_data as _get_data
from .netdata_config import netdata_state_location as _netdata_state_location
from .netdata_config import netdata_storage_location as _netdata_storage_location
from .netdata_config import post_dataset_mount_action as _post_dataset_mount_action
from .netdata_config import start_service as _start_service
from .realtime import ReportingRealtimeService

if typing.TYPE_CHECKING:
    from middlewared.main import Middleware

__all__ = ('ReportingService',)


class ReportingService(GenericConfigService[ReportingEntry]):

    _svc_part: ReportingConfigServicePart

    class Config:
        cli_namespace = 'system.reporting'
        entry = ReportingEntry
        generic = True
        role_prefix = 'REPORTING'

    def __init__(self, middleware: Middleware) -> None:
        super().__init__(middleware)
        self.exporters = ReportingExportsService(middleware)
        self.realtime = ReportingRealtimeService(middleware)
        self._svc_part = ReportingConfigServicePart(self.context)
        self._disks = CurrentDisks(disk_identifier)

    @api_method(ReportingUpdateArgs, ReportingUpdateResult, check_annotations=True)
    async def do_update(self, data: ReportingUpdate) -> ReportingEntry:
        """
        Update reporting configuration settings.

        These are settings of :method:`metrics.update`. A number of days outside of its limits is saved as the nearest
        value that it allows. A change restarts the metrics service.
        """
        return await self._svc_part.do_update(data)

    @filterable_api_method(roles=['REPORTING_READ'], item=ReportingGraphsItem, cli_private=True, check_annotations=True)
    def graphs(
        self, filters: list[typing.Any], options: QueryOptions,
    ) -> list[ReportingGraphsItem] | ReportingGraphsItem | int:
        """
        List the reporting graphs available to be queried, each describing a metric type along with the
        instance identifiers (if any) that can be reported on. Pass the resulting graph names to
        :method:`reporting.get_data` to retrieve the corresponding data points.
        """
        return to_entries(list_graphs(self.context, self._disks, filters, options), ReportingGraphsItem)

    @api_method(
        ReportingGetDataArgs, ReportingGetDataResult, roles=['REPORTING_READ'], cli_private=True,
        check_annotations=True,
    )
    def get_data(self, graphs: list[GraphIdentifier], query: ReportingQuery) -> list[ReportingGetDataResponse]:
        """
        Get reporting data for given graphs.

        List of possible graphs can be retrieved using :method:`reporting.graphs` call.

        For the time period of the graph either ``unit`` and ``page`` OR ``start`` and ``end`` should be
        used, not both.

        The graphs of a UPS have no data.
        """
        return _get_data(self.context, self._disks, wanted_graphs(graphs), query)

    @api_method(
        ReportingGraphArgs, ReportingGraphResult, roles=['REPORTING_READ'], cli_private=True, check_annotations=True,
    )
    def graph(self, name: str, query: ReportingQuery) -> list[ReportingGetDataResponse]:
        """
        Get reporting data for ``name`` graph.
        """
        return _get_data(self.context, self._disks, {name: None}, query)

    @api_method(
        ReportingNetdataGraphArgs, ReportingNetdataGraphResult, roles=['REPORTING_READ'], cli_private=True,
        check_annotations=True,
    )
    def netdata_graph(self, name: str, query: ReportingQuery) -> list[ReportingGetDataResponse]:
        """
        Get reporting data for ``name`` graph.
        """
        return _get_data(self.context, self._disks, {name: None}, query)

    @filterable_api_method(
        roles=['REPORTING_READ'], item=ReportingNetdataGraphsItem, cli_private=True, check_annotations=True,
    )
    def netdata_graphs(
        self, filters: list[typing.Any], options: QueryOptions,
    ) -> list[ReportingNetdataGraphsItem] | ReportingNetdataGraphsItem | int:
        """
        Get reporting netdata graphs.
        """
        return to_entries(list_graphs(self.context, self._disks, filters, options), ReportingNetdataGraphsItem)

    @api_method(
        ReportingNetdataGetDataArgs, ReportingNetdataGetDataResult, roles=['REPORTING_READ'], cli_private=True,
        check_annotations=True,
    )
    def netdata_get_data(
        self, graphs: list[GraphIdentifier], query: ReportingQuery,
    ) -> list[ReportingGetDataResponse]:
        """
        Get reporting data for given graphs.

        List of possible graphs can be retrieved using :method:`reporting.netdata_graphs` call.

        The graphs of a UPS have no data.
        """
        return _get_data(self.context, self._disks, wanted_graphs(graphs), query)

    @private
    def cpu_temperatures(self) -> dict[str, float]:
        return _cpu_temperatures()

    @private
    def netdata_storage_location(self) -> str | None:
        return _netdata_storage_location(self.context)

    @private
    def netdata_state_location(self) -> str:
        return _netdata_state_location()

    @private
    def post_dataset_mount_action(self) -> None:
        _post_dataset_mount_action(self.context)

    @private
    async def start_service(self) -> None:
        await _start_service(self.context)
