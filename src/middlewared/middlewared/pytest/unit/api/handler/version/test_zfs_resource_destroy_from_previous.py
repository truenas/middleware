import pytest

from middlewared.api.base.handler.accept import validate_model
from middlewared.api.base.handler.version import APIVersion, APIVersionsAdapter
from middlewared.api.v27_0_0.zfs_resource_crud import ZFSResourceDestroyArgs as ZFSResourceDestroyArgs_v27_0_0
from middlewared.api.v27_1_0.zfs_resource_crud import ZFSResourceDestroyArgs as ZFSResourceDestroyArgs_v27_1_0

from .utils import TestModelProvider


@pytest.mark.asyncio
@pytest.mark.parametrize("recursive", [True, False])
async def test_recursive_destroy_from_v27_0_includes_clones(recursive):
    adapter = APIVersionsAdapter(
        [
            APIVersion("v27.0.0", TestModelProvider({"ZFSResourceDestroyArgs": ZFSResourceDestroyArgs_v27_0_0})),
            APIVersion("v27.1.0", TestModelProvider({"ZFSResourceDestroyArgs": ZFSResourceDestroyArgs_v27_1_0})),
        ]
    )
    value = {"data": {"path": "tank/ds", "recursive": recursive}}

    result = await adapter.adapt(value, "ZFSResourceDestroyArgs", "v27.0.0", "v27.1.0")

    assert result["data"]["destroy_clones"] is recursive
    validate_model(ZFSResourceDestroyArgs_v27_1_0, result)
