from typing import Literal

from middlewared.api.base import MAX_SCRUB_THRESHOLD, Field, model

__all__ = [
    "ZpoolScrubRun",
    "ZpoolScrubRunArgs",
    "ZpoolScrubRunResult",
]


@model
class ZpoolScrubRun:
    pool_name: str = Field(description="Name of the zpool.")
    scan_type: Literal["SCRUB", "ERRORSCRUB"] = Field(
        default="SCRUB",
        description="SCRUB: full data integrity scan. ERRORSCRUB: targeted scan of blocks with known errors.",
    )
    action: Literal["START", "PAUSE", "CANCEL"] = Field(
        default="START",
        description="START: begin or resume. PAUSE: pause in-progress scan. CANCEL: stop entirely.",
    )
    threshold: int = Field(
        default=35,
        le=MAX_SCRUB_THRESHOLD,
        description="Days before a scrub is due when the scrub should start.",
    )


@model
class ZpoolScrubRunArgs:
    data: ZpoolScrubRun = Field(description="Scrub run parameters.")


@model
class ZpoolScrubRunResult:
    result: None
