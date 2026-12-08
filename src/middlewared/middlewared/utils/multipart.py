from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any, BinaryIO
from uuid import uuid4

CHUNK_SIZE = 1024 * 1024


def quote_param(value: str) -> str:
    # This is the escape that urllib3 uses. A value cannot close the quoted string or start a new header line.
    return value.replace('"', '%22').replace('\r', '%0D').replace('\n', '%0A')


@dataclass(slots=True, repr=False)
class MultipartBody:
    """
    A multipart/form-data body for `requests` that sends one file in chunks.

    With `files=`, `requests` reads all of the file into memory before it sends it. Give an instance of this
    class as `data=` and send `content_type` as the Content-Type header. Then only one chunk is in memory.

    `requests` reads the `len` attribute. If `size` is known, `requests` sends a Content-Length header and this
    body sends exactly `size` bytes of the file. If `size` is None, for example for a pipe, `requests` uses
    chunked transfer encoding and this body sends the file until EOF.

    The repr is off because `fields` and `head` can hold a secret, for example a support token.
    """
    fields: Mapping[str, Any]
    file_field: str
    filename: str
    file: BinaryIO
    size: int | None = None
    content_type: str = field(init=False)
    head: bytes = field(init=False)
    tail: bytes = field(init=False)
    len: int | None = field(init=False)

    def __post_init__(self) -> None:
        boundary = uuid4().hex
        self.content_type = f'multipart/form-data; boundary={boundary}'
        parts: list[str] = []
        for name, value in self.fields.items():
            if value is not None:
                parts.append(
                    f'--{boundary}\r\nContent-Disposition: form-data; name="{quote_param(name)}"\r\n\r\n'
                    f'{value}\r\n'
                )
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{quote_param(self.file_field)}"; '
            f'filename="{quote_param(self.filename)}"\r\n\r\n'
        )
        self.head = ''.join(parts).encode()
        self.tail = f'\r\n--{boundary}--\r\n'.encode()
        self.len = None if self.size is None else len(self.head) + self.size + len(self.tail)

    def __iter__(self) -> Iterator[bytes]:
        yield self.head
        if self.size is None:
            while chunk := self.file.read(CHUNK_SIZE):
                yield chunk
        else:
            remaining = self.size
            while remaining:
                if not (chunk := self.file.read(min(CHUNK_SIZE, remaining))):
                    raise OSError(f'{self.filename}: file became smaller while it was sent')
                remaining -= len(chunk)
                yield chunk
        yield self.tail
