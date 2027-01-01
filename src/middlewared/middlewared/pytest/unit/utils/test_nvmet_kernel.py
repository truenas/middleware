import pathlib

import pytest

from middlewared.utils.nvmet import kernel

SUBNQN = "nqn.2011-06.com.truenas:uuid:68bf9433-63ef-49f5-a921-4c0f8190fd94:subsys1"
DEFAULT_GROUPS = {
    "ports": ("ana_groups", "referrals", "subsystems"),
    "subsystems": ("allowed_hosts", "namespaces"),
}


@pytest.fixture
def configfs(tmp_path, monkeypatch):
    """A directory that, like configfs, adds the default groups to each new port and subsystem."""
    for name in ("hosts", "ports", "subsystems"):
        (tmp_path / name).mkdir()

    mkdir = pathlib.Path.mkdir

    def mkdir_with_default_groups(self, *args, **kwargs):
        mkdir(self, *args, **kwargs)
        if self.parent.parent == tmp_path:
            for group in DEFAULT_GROUPS.get(self.parent.name, ()):
                mkdir(self / group)

    monkeypatch.setattr(pathlib.Path, "mkdir", mkdir_with_default_groups)
    monkeypatch.setattr(kernel, "NVMET_KERNEL_CONFIG_DIR", str(tmp_path))
    # The attribute files do not exist until they are written, so do not wait for them
    monkeypatch.setattr(kernel.time, "sleep", lambda seconds: None)
    return tmp_path


def render_ctx():
    port = {
        "id": 1,
        "index": 1,
        "addr_trtype": "TCP",
        "addr_adrfam": "IPV4",
        "addr_traddr": "192.0.2.1",
        "addr_trsvcid": 4420,
        "enabled": True,
    }
    subsys = {"id": 1, "subnqn": SUBNQN, "serial": "abc123", "allow_any_host": True, "ana": None}
    namespace = {
        "nsid": 1,
        "subsys": subsys,
        "device_type": "ZVOL",
        "device_path": "zvol/tank/zvol1",
        "device_uuid": "9b4f7a3e-3c0d-4b53-8f7e-0c6c8d6d6a11",
        "device_nguid": "e5a1a7ce-7a0b-4d3e-9a52-2b8f0d9c4a77",
        "enabled": True,
        "locked": False,
    }
    return {
        "failover.licensed": False,
        "failover.node": "MANUAL",
        "failover.status": "SINGLE",
        "nvmet.global.ana_active": False,
        "nvmet.global.ana_enabled": False,
        "nvmet.global.rdma_enabled": False,
        "nvmet.host.query": [],
        "nvmet.host_subsys.query": [],
        "nvmet.namespace.query": [namespace],
        "nvmet.port.query": [port],
        "nvmet.port.usage": {
            "ana_port_ids": [],
            "ana_referrals": [],
            "non_ana_port_ids": [1],
            "non_ana_referrals": [],
        },
        "nvmet.port_subsys.query": [{"port": port, "subsys": subsys}],
        "nvmet.subsys.firmware": "28.0.0",
        "nvmet.subsys.model": "TrueNAS",
        "nvmet.subsys.query": [subsys],
    }


def test_namespaces_are_enabled_before_the_port_is_linked(configfs, monkeypatch):
    """The first link starts the listener, so a host could connect before its namespaces exist."""
    enabled_at_link = []
    symlink_to = pathlib.Path.symlink_to

    def record_namespaces(self, target, *args, **kwargs):
        enabled_at_link.append([path.read_text() for path in target.glob("namespaces/*/enable")])
        symlink_to(self, target, *args, **kwargs)

    monkeypatch.setattr(pathlib.Path, "symlink_to", record_namespaces)

    kernel.write_config(render_ctx())

    assert (configfs / "ports/1/subsystems" / SUBNQN).is_symlink()
    assert enabled_at_link == [["1\n"]]
