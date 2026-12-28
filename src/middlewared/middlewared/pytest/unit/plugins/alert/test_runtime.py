from dataclasses import dataclass
from datetime import datetime
from unittest.mock import AsyncMock, Mock

import pytest
from truenas_api_client import ejson

from middlewared.alert.base import (
    Alert,
    AlertCategory,
    AlertClass,
    AlertClassConfig,
    AlertLevel,
    AlertSource,
    UnavailableException,
)
from middlewared.plugins.alert import queries, runtime
from middlewared.plugins.alert.state import AlertFailoverInfo, AlertState


@dataclass(kw_only=True)
class RuntimeTestAlert(AlertClass):
    config = AlertClassConfig(
        category=AlertCategory.SYSTEM,
        level=AlertLevel.WARNING,
        title="Runtime test",
        text="Runtime test %(name)s",
    )

    name: str


class RuntimeTestCheckAlertSource(AlertSource):
    async def check(self, shared_context):
        return Alert(RuntimeTestAlert(name="checked"))


class RuntimeTestReconcileAlertSource(AlertSource):
    """Records the current alerts that each run is given."""

    def __init__(self, middleware):
        super().__init__(middleware)
        self.given = []

    async def reconcile(self, current_alerts, shared_context):
        self.given.append(current_alerts)
        return []


class RuntimeTestUnavailableAlertSource(AlertSource):
    async def check(self, shared_context):
        raise UnavailableException()


def runtime_test_alert(name, node, source="RuntimeTestReconcile", dismissed=False):
    """An alert as the runtime keeps it, with naive UTC timestamps."""
    return Alert(
        RuntimeTestAlert(name=name),
        datetime=datetime(2026, 1, 1, 12, 0),
        last_occurrence=datetime(2026, 1, 2, 12, 0),
        node=node,
        dismissed=dismissed,
        _uuid=f"uuid-{name}",
        _source=source,
    )


async def run_alerts(monkeypatch, state, standby_state=None):
    """Run the alerts on controller A. Controller B is asked for its alerts only if it has a `standby_state`."""

    async def call(method, remote_method, params, *args):
        # Like `failover.call_remote`, pass the arguments and the result of the standby's `alert.run_source` as JSON.
        assert (method, remote_method) == ("failover.call_remote", "alert.run_source")
        result = await queries.run_source(Mock(), standby_state, *ejson.loads(ejson.dumps(params)))
        return ejson.loads(ejson.dumps(result))

    context = Mock()
    context.middleware.call = call
    # Every source runs and every alert class applies.
    context.call2 = AsyncMock(return_value=Mock())
    failover_info = AlertFailoverInfo(
        this_node="A", other_node="B", run_on_backup_node=standby_state is not None, past_failover_blackout=True
    )
    monkeypatch.setattr(runtime, "get_failover_info", AsyncMock(return_value=failover_info))

    await runtime.run_alerts(context, state)


@pytest.mark.asyncio
async def test_run_source_calls_check_unless_the_source_reconciles():
    current = [runtime_test_alert("previous", "A")]
    checked = RuntimeTestCheckAlertSource(Mock())
    reconciled = RuntimeTestReconcileAlertSource(Mock())
    state = AlertState({checked.name: checked, reconciled.name: reconciled})

    alerts = await runtime.run_source(Mock(), state, checked.name, current)
    await runtime.run_source(Mock(), state, reconciled.name, current)

    assert [alert.instance.name for alert in alerts] == ["checked"]
    assert reconciled.given == [current]


@pytest.mark.asyncio
async def test_run_alerts_gives_each_controller_its_own_current_alerts(monkeypatch):
    active, standby = RuntimeTestReconcileAlertSource(Mock()), RuntimeTestReconcileAlertSource(Mock())
    this_node = runtime_test_alert("a", "A")
    other_node = runtime_test_alert("b", "B", dismissed=True)
    state = AlertState({active.name: active})
    state.alerts = [this_node, other_node, runtime_test_alert("c", "A", source="RuntimeTestCheck")]

    await run_alerts(monkeypatch, state, AlertState({standby.name: standby}))

    # Each controller gets this source's alerts for itself, and the standby gets them as the active has them.
    assert active.given == [[this_node]]
    assert standby.given == [[other_node]]


@pytest.mark.asyncio
async def test_run_alerts_clears_the_alerts_of_a_controller_that_was_not_checked(monkeypatch):
    source = RuntimeTestUnavailableAlertSource(Mock())
    state = AlertState({source.name: source})
    state.alerts = [runtime_test_alert("a", "A", source.name), runtime_test_alert("b", "B", source.name)]

    # The source is unavailable on this controller, and the standby is not asked.
    await run_alerts(monkeypatch, state)

    assert state.alerts == []
