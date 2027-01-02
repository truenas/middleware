from middlewared.api.base import Field, model

__all__ = [
    "PoolDatasetSnapshotCountArgs",
    "PoolDatasetSnapshotCountResult",
]


@model
class PoolDatasetSnapshotCountArgs:
    dataset: str = Field(description="The dataset path to count snapshots for.")


@model
class PoolDatasetSnapshotCountResult:
    result: int = Field(description="The number of snapshots for the specified dataset.")
