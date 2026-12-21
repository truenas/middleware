import contextlib
import os
import sys

from middlewared.test.integration.utils import call, disable_failover, ssh
from middlewared.test.integration.utils.client import truenas_server

try:
    apifolder = os.getcwd()
    sys.path.append(apifolder)
    from auto_config import ha
    from auto_config import interface as primary_interface
except ImportError:
    ha = False
    primary_interface = None

__all__ = ["commit_and_checkin", "configured_interface", "created_interface", "dummy_interfaces"]


def commit_and_checkin():
    call("interface.commit", {"rollback": True, "checkin_timeout": 30})
    assert call("interface.checkin_waiting") > 0
    call("interface.checkin")
    assert call("interface.checkin_waiting") is None
    assert call("interface.has_pending_changes") is False


def node_ips():
    ips = [None]
    if ha:
        remote_node = call("failover.call_remote", "failover.node")
        ips.append({"A": truenas_server.nodea_ip, "B": truenas_server.nodeb_ip}[remote_node])
    return ips


def forget_interfaces(names):
    with disable_failover():
        if call("interface.has_pending_changes"):
            call("interface.rollback")
        for name in names:
            for vlan in call("interface.query", [["type", "=", "VLAN"], ["vlan_parent_interface", "=", name]]):
                call("interface.delete", vlan["name"])
            if call("interface.query", [["name", "=", name]]):
                call("interface.delete", name)
        if call("interface.has_pending_changes"):
            call("interface.commit", {"rollback": False})


@contextlib.contextmanager
def dummy_interfaces(*names):
    """Yield the names of dummy links that exist on every node for the duration of the block.

    The primary interface must already be in the database. The first interface that enters the
    database makes `interface.sync` unconfigure every other link.
    On exit the dummies and the VLANs on them leave the database, then the links are deleted.
    """
    assert call("datastore.query", "network.interfaces", [["int_interface", "=", primary_interface]])
    ips = node_ips()
    for ip in ips:
        for name in names:
            ssh(f"ip link del {name}", ip=ip, check=False)
            ssh(f"ip link add {name} type dummy", ip=ip)
            ssh(f"ip link set {name} up", ip=ip)
    try:
        yield names
    finally:
        forget_interfaces(names)
        for ip in ips:
            for name in names:
                ssh(f"ip link del {name}", ip=ip, check=False)


@contextlib.contextmanager
def created_interface(payload):
    """Yield the committed `interface.create` result and delete the interface on exit."""
    with disable_failover():
        entry = call("interface.create", payload)
        commit_and_checkin()
    try:
        yield entry
    finally:
        forget_interfaces([entry["name"]])


@contextlib.contextmanager
def configured_interface(name, payload):
    """Yield the committed `interface.update` result and remove the interface config on exit."""
    with disable_failover():
        entry = call("interface.update", name, payload)
        commit_and_checkin()
    try:
        yield entry
    finally:
        forget_interfaces([name])
