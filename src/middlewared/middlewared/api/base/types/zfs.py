from typing import Annotated, Any

from pydantic import BeforeValidator

from middlewared.utils.size import zfs_size_bytes

__all__ = ["MAX_SCRUB_THRESHOLD", "ZFSSize", "ZFSSpaceLimit"]

# The scrub start check looks back `threshold` days from now. A threshold larger than the current Unix time in days
# moves that point before 1970, the pool history lookup then finds no entries, and the scrub starts even though the
# pool was created or scrubbed recently.
MAX_SCRUB_THRESHOLD = 10000


def _space_limit(value: Any) -> int:
    if value == "none":
        return 0
    return zfs_size_bytes(value)


ZFSSize = Annotated[int, BeforeValidator(zfs_size_bytes)]
ZFSSpaceLimit = Annotated[int, BeforeValidator(_space_limit)]
