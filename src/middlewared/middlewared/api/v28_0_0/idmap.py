from middlewared.api.base import model

__all__ = [
    "IdmapDomainClearIdmapCacheArgs",
    "IdmapDomainClearIdmapCacheResult",
]


@model
class IdmapDomainClearIdmapCacheArgs:
    pass


@model
class IdmapDomainClearIdmapCacheResult:
    result: None
