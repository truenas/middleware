from pydantic import Field

from middlewared.api.base import BaseModel, Multiline, NonEmptyString

__all__ = ["FilesystemCompatibilityPathConsumer"]


class FilesystemCompatibilityPathConsumer(BaseModel):
    service: NonEmptyString = Field(description="Namespace of the service the consumer belongs to.")
    id: int | str = Field(description="Identifier of the consumer: the share, task or container id, or the app name.")
    name: Multiline[NonEmptyString] = Field(description="Human-readable name of the consumer.")
    path: NonEmptyString = Field(description="The host path the consumer uses.")
