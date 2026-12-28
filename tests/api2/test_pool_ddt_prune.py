import pytest

from truenas_api_client import ClientException

from middlewared.test.integration.assets.pool import another_pool
from middlewared.test.integration.utils import call, ssh


@pytest.fixture(scope="module")
def pool():
    with another_pool({"name": "test_ddt_prune"}):
        yield "test_ddt_prune"


@pytest.mark.parametrize(
    "options,expected",
    [
        ({"days": 14}, "    input:\n        ddt_prune_unit: 1\n        ddt_prune_amount: 1209600\n"),
        ({"days": 1}, "    input:\n        ddt_prune_unit: 1\n        ddt_prune_amount: 86400\n"),
        ({"percentage": 14}, "    input:\n        ddt_prune_unit: 2\n        ddt_prune_amount: 14\n"),
    ],
)
def test_ddt_prune_amount_that_the_kernel_receives(pool, options, expected):
    call("pool.ddt_prune", {"pool_name": pool, **options}, job=True)

    assert ssh("zpool history -i test_ddt_prune").split("ioctl zpool_ddt_prune\n")[-1].startswith(expected)


def test_ddt_prune_keeps_days_in_history(pool):
    call("pool.ddt_prune", {"pool_name": pool, "days": 14}, job=True)

    assert (
        ssh("zpool history test_ddt_prune")
        .splitlines()[-2]
        .endswith("py-libzfs: zpool ddt-prune{'-d'}{14} test_ddt_prune")
    )


@pytest.mark.parametrize(
    "options,error",
    [
        ({"days": 14, "percentage": 14}, "Percentage or days must be provided, not both"),
        ({}, "Percentage or days must be provided"),
    ],
)
def test_ddt_prune_rejects_wrong_options(pool, options, error):
    with pytest.raises(ClientException) as e:
        call("pool.ddt_prune", {"pool_name": pool, **options}, job=True)

    assert e.value.error == f"[EFAULT] {error}"


def test_ddt_prune_rejects_a_missing_pool():
    with pytest.raises(ClientException) as e:
        call("pool.ddt_prune", {"pool_name": "ddt_prune_no_such_pool", "days": 1}, job=True)

    assert e.value.error == "[EZFS_NOENT] Pool ddt_prune_no_such_pool not found"
