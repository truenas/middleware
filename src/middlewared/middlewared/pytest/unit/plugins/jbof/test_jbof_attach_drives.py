"""``jbof.attach_drives`` tries connecting a JBOF's drives again only when asked to.

``jbof.reapply_config`` asks for retries: after a JBOF has been unreachable, ``nvme connect-all`` fails
while the host's persistent discovery controller is between reconnect attempts. ``jbof.create`` and
the failover path don't, so their timing is unchanged.
"""

from unittest.mock import AsyncMock, Mock, call

import pytest

from middlewared.plugins.jbof import wiring
from middlewared.plugins.jbof.wiring import JBOFService
from middlewared.pytest.unit.middleware import Middleware
from middlewared.service import CallError, ValidationErrors

JBOF_IP = "169.254.20.1"
FAILED = CallError("Failed connect NVMe disks: Failed to open ctrl nvme0, errno 11")


@pytest.fixture
def sleep(monkeypatch):
    sleep = AsyncMock()
    monkeypatch.setattr(wiring.asyncio, "sleep", sleep)
    return sleep


def service(node="", **calls):
    """A JBOFService with one fabric link, from ``node`` ("" when not HA), and the given calls mocked."""
    middleware = Middleware()
    middleware["rdma.interface.query"] = Mock(return_value=[{"node": node, "address": "169.254.20.2"}])
    for name, mock in calls.items():
        middleware[name.replace("__", ".")] = mock
    return JBOFService(middleware)


@pytest.mark.asyncio
async def test_no_retry_by_default(sleep):
    # As for jbof.create: a failure is reported at once.
    connect = Mock(side_effect=FAILED)
    jbof = service(jbof__nvme_connect=connect)
    with pytest.raises(CallError):
        await jbof.attach_drives("jbof_create.mgmt_ip1", ValidationErrors())
    connect.assert_called_once_with(JBOF_IP)
    sleep.assert_not_awaited()


@pytest.mark.asyncio
async def test_retry_until_connected(sleep):
    connect = Mock(side_effect=[FAILED, FAILED, True])
    jbof = service(jbof__nvme_connect=connect)
    await jbof.attach_drives("jbof.reapply_config", ValidationErrors(), 2)
    assert connect.call_args_list == [call(JBOF_IP)] * 3
    assert sleep.await_args_list == [call(JBOFService.NVME_CONNECT_RETRY_SECS)] * 2


@pytest.mark.asyncio
async def test_retries_run_out(sleep):
    connect = Mock(side_effect=FAILED)
    jbof = service(jbof__nvme_connect=connect)
    with pytest.raises(CallError):
        await jbof.attach_drives("jbof.reapply_config", ValidationErrors(), 2)
    assert connect.call_count == 3


@pytest.mark.asyncio
async def test_retry_on_the_other_controller(sleep):
    # On HA, the other controller connects its own drives; the retry happens here, so the call it
    # receives is the same as before (it may run an older version during an upgrade).
    call_remote = AsyncMock(side_effect=[FAILED, True])
    jbof = service(
        node="B",
        failover__licensed=AsyncMock(return_value=True),
        failover__remote_connected=AsyncMock(return_value=True),
        failover__node=AsyncMock(return_value="A"),
        failover__call_remote=call_remote,
    )
    await jbof.attach_drives("jbof.reapply_config", ValidationErrors(), 2)
    assert call_remote.call_args_list == [call("jbof.nvme_connect", [JBOF_IP])] * 2


@pytest.mark.asyncio
async def test_other_controller_without_the_method_is_not_retried(sleep):
    call_remote = AsyncMock(side_effect=CallError("no such method", CallError.ENOMETHOD))
    jbof = service(
        node="B",
        failover__licensed=AsyncMock(return_value=True),
        failover__remote_connected=AsyncMock(return_value=True),
        failover__node=AsyncMock(return_value="A"),
        failover__call_remote=call_remote,
    )
    await jbof.attach_drives("jbof.reapply_config", ValidationErrors(), 2)
    call_remote.assert_awaited_once()
    sleep.assert_not_awaited()
