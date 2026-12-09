import pytest

from middlewared.service_exception import InstanceNotFound
from middlewared.test.integration.assets.nvmet import nvmet_namespace, nvmet_subsys
from middlewared.test.integration.assets.pool import another_pool, dataset
from middlewared.test.integration.utils import call, ssh, wait_for_device

from assets.websocket.service import ensure_service_started

MiB = 1024 * 1024
PASSPHRASE = "nvmetattach12345"


@pytest.fixture(scope="module")
def nvmet_running():
    with ensure_service_started("nvmet"):
        yield


def configfs_enable(subsys: dict, namespace: dict) -> str:
    return ssh(
        f"cat /sys/kernel/config/nvmet/subsystems/{subsys['subnqn']}/namespaces/{namespace['nsid']}/enable"
    ).strip()


def test_export_disables_namespace_and_import_enables_it(nvmet_running):
    with another_pool({"name": "test_nvmet_export"}) as pool:
        call("pool.dataset.create", {"name": "test_nvmet_export/ns", "type": "VOLUME", "volsize": MiB})
        wait_for_device("/dev/zvol/test_nvmet_export/ns")
        with nvmet_subsys("test_nvmet_export") as subsys:
            with nvmet_namespace(subsys["id"], "zvol/test_nvmet_export/ns") as namespace:
                assert configfs_enable(subsys, namespace) == "1"

                call("pool.export", pool["id"], job=True)
                assert call("nvmet.namespace.get_instance", namespace["id"])["enabled"] is False
                assert configfs_enable(subsys, namespace) == "0"

                call("pool.import_pool", {"guid": pool["guid"], "name": "test_nvmet_export"}, job=True)
                wait_for_device("/dev/zvol/test_nvmet_export/ns")
                assert call("nvmet.namespace.get_instance", namespace["id"])["enabled"] is True
                assert configfs_enable(subsys, namespace) == "1"


def test_cascade_export_deletes_namespace(nvmet_running):
    with another_pool({"name": "test_nvmet_cascade"}) as pool:
        call("pool.dataset.create", {"name": "test_nvmet_cascade/ns", "type": "VOLUME", "volsize": MiB})
        wait_for_device("/dev/zvol/test_nvmet_cascade/ns")
        with nvmet_subsys("test_nvmet_cascade") as subsys:
            with nvmet_namespace(subsys["id"], "zvol/test_nvmet_cascade/ns", delete_exist_precheck=True) as namespace:
                call("pool.export", pool["id"], {"cascade": True, "destroy": True}, job=True)

                with pytest.raises(InstanceNotFound):
                    call("nvmet.namespace.get_instance", namespace["id"])
                assert (
                    ssh(
                        f"test -e /sys/kernel/config/nvmet/subsystems/{subsys['subnqn']}/namespaces/{namespace['nsid']}"
                        " && echo yes || echo no"
                    ).strip()
                    == "no"
                )


def test_lock_stops_namespace_and_unlock_starts_it(nvmet_running):
    encryption = {
        "encryption": True,
        "inherit_encryption": False,
        "encryption_options": {"generate_key": False, "passphrase": PASSPHRASE},
    }
    with dataset("test_nvmet_lock", encryption) as parent:
        with dataset("test_nvmet_lock/ns", {"type": "VOLUME", "volsize": MiB}) as zvol:
            wait_for_device(f"/dev/zvol/{zvol}")
            with nvmet_subsys("test_nvmet_lock") as subsys:
                with nvmet_namespace(subsys["id"], f"zvol/{zvol}") as namespace:
                    assert configfs_enable(subsys, namespace) == "1"

                    call("pool.dataset.lock", parent, job=True)
                    assert call("nvmet.namespace.get_instance", namespace["id"])["enabled"] is True
                    assert call("nvmet.namespace.get_instance", namespace["id"])["locked"] is True
                    assert configfs_enable(subsys, namespace) == "0"

                    call(
                        "pool.dataset.unlock",
                        parent,
                        {
                            "datasets": [{"name": parent, "passphrase": PASSPHRASE}],
                        },
                        job=True,
                    )
                    wait_for_device(f"/dev/zvol/{zvol}")
                    assert call("nvmet.namespace.get_instance", namespace["id"])["locked"] is False
                    assert configfs_enable(subsys, namespace) == "1"
