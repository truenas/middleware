from __future__ import annotations

from typing import TYPE_CHECKING, Any

from middlewared.api.current import ZpoolListOptions
from middlewared.utils.zfs import query_imported_fast_impl

if TYPE_CHECKING:
    from middlewared.main import Middleware

__all__ = ("SharedContext",)


class SharedContext:
    """
    Data that the alert sources of one run share. Each method reads its data once, when a source first needs it. A read
    that fails is not kept, so it fails only for the source that asked for it.

    The methods block, so call them in a thread. Do not modify what they return.
    """

    def __init__(self) -> None:
        self.pools: list[dict[str, Any]] | None = None

    def get_pools(self, middleware: Middleware) -> list[dict[str, Any]]:
        """
        Every imported pool, including the boot pool and pools that are not in the database.
        """
        if self.pools is None:
            self.pools = middleware.call_sync2(
                middleware.services.zpool.list_impl,
                ZpoolListOptions(
                    pool_names=[pool["name"] for pool in query_imported_fast_impl().values()],
                    properties=["capacity", "class_special_usable", "class_special_used"],
                    scan=True,
                ),
            )
        return self.pools
