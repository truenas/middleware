from middlewared.test.integration.assets.pool import another_pool
from middlewared.test.integration.utils import call


def test_get_disks_includes_support_vdevs_and_spares():
    with another_pool(
        topology=(
            4,
            lambda disks: {
                "data": [{"type": "STRIPE", "disks": disks[0:1]}],
                "cache": [{"type": "STRIPE", "disks": disks[1:2]}],
                "log": [{"type": "STRIPE", "disks": disks[2:3]}],
                "spares": disks[3:4],
            },
        )
    ) as p:
        expected = [p["topology"][key][0]["disk"] for key in ("data", "cache", "log", "spare")]

        assert call("pool.get_disks", p["id"]) == expected


def test_get_disks_skips_draid_distributed_spare():
    with another_pool(
        topology=(
            3,
            lambda disks: {
                "data": [
                    {
                        "type": "DRAID1",
                        "disks": disks[0:3],
                        "draid_data_disks": 1,
                        "draid_spare_disks": 1,
                    }
                ],
            },
        )
    ) as p:
        disks = sorted(vdev["disk"] for vdev in p["topology"]["data"][0]["children"] if vdev["disk"])

        assert len(disks) == 3
        assert sorted(call("pool.get_disks", p["id"])) == disks
