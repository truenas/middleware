from __future__ import annotations

import base64
import errno
import json
import time
import typing
from xml.etree import ElementTree

from truenas_pylibvirt import GuestAgentError

from middlewared.api.current import VMGuestExec, VMGuestExecOptions
from middlewared.service import CallError, ServiceContext

if typing.TYPE_CHECKING:
    from middlewared.utils.types import AuditCallback


def qemu_ga_states(context: ServiceContext, uuids: list[str]) -> dict[str, bool]:
    """Return whether the `qemu-ga` channel is open, for each of `uuids` that has a libvirt domain."""
    connection = context.middleware.libvirt_domains_manager.vms_connection
    states = {}
    for uuid in uuids:
        try:
            domain = connection.get_domain(uuid)
            if domain is None:
                continue
            # libvirt sets `state` on the channel target of a live domain when the guest opens or closes the port.
            target = ElementTree.fromstring(domain.XMLDesc()).find(
                "./devices/channel/target[@name='org.qemu.guest_agent.0']"
            )
            states[uuid] = target is not None and target.get("state") == "connected"
        except Exception:
            # A domain that stops during the read must not break vm.query.
            context.logger.debug("Failed to read qemu-ga state of domain %s", uuid, exc_info=True)
    return states


def guest_exec(
    context: ServiceContext,
    id_: int,
    options: VMGuestExecOptions,
    *,
    audit_callback: AuditCallback,
) -> VMGuestExec:
    vm = context.call_sync2(context.s.vm.get_instance, id_)
    audit_callback(vm.name)
    connection = context.middleware.libvirt_domains_manager.vms_connection
    domain = connection.get_domain(vm.uuid)
    if domain is None:
        raise CallError(f"VM {vm.name!r} is not running")

    arguments: dict[str, typing.Any] = {
        "path": options.command[0],
        "arg": options.command[1:],
        "env": options.env,
        "capture-output": True,
    }
    input_data = options.input_data.get_secret_value()
    if input_data is not None:
        arguments["input-data"] = base64.b64encode(input_data.encode()).decode()

    deadline = time.monotonic() + options.timeout
    try:
        pid = json.loads(
            connection.guest_agent_command(
                domain,
                json.dumps({"execute": "guest-exec", "arguments": arguments}),
            )
        )["return"]["pid"]
        while True:
            # qemu-ga forgets the process once it reports the exit, so this result is read only once.
            status = json.loads(
                connection.guest_agent_command(
                    domain,
                    json.dumps({"execute": "guest-exec-status", "arguments": {"pid": pid}}),
                )
            )["return"]
            if status["exited"]:
                break
            if time.monotonic() >= deadline:
                raise CallError(
                    f"VM {vm.name!r}: process {pid} still runs in the guest after {options.timeout} seconds",
                    errno.ETIMEDOUT,
                )
            time.sleep(1)
    except GuestAgentError as e:
        raise CallError(f"VM {vm.name!r}: {e}")

    return VMGuestExec(
        exit_code=status.get("exitcode"),
        signal=status.get("signal"),
        stdout=base64.b64decode(status.get("out-data", "")).decode(errors="replace"),
        stderr=base64.b64decode(status.get("err-data", "")).decode(errors="replace"),
    )
