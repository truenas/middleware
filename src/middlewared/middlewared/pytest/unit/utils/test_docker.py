import io

import pytest

from middlewared.plugins.apps.ix_apps.docker.images import parse_repository_tag
from middlewared.utils.docker import DockerStream


def make_stream(data: bytes) -> DockerStream:
    stream = DockerStream.__new__(DockerStream)
    stream.response = io.BytesIO(data)  # type: ignore[assignment]
    stream.stopped = False
    return stream


def test_log_entries_without_tty():
    # Each entry has an 8-byte header. Byte 0 is the stream (1 is stdout, 2 is stderr) and bytes 4 to 7 are the size.
    data = b"\x01\x00\x00\x00\x00\x00\x00\x04out\n" + b"\x02\x00\x00\x00\x00\x00\x00\x04err\n"
    assert list(make_stream(data).log_entries(tty=False)) == [b"out\n", b"err\n"]


def test_log_entries_with_tty():
    assert list(make_stream(b"one\r\ntwo\r\n").log_entries(tty=True)) == [b"one\r\n", b"two\r\n"]


def test_json_lines():
    assert list(make_stream(b'{"status": "a"}\n\n{"status": "b"}\n').json_lines()) == [{"status": "a"}, {"status": "b"}]


@pytest.mark.parametrize(
    "image,expected",
    [
        ("busybox", ("busybox", None)),
        ("busybox:1.37", ("busybox", "1.37")),
        ("localhost:5000/image", ("localhost:5000/image", None)),
        ("localhost:5000/image:2", ("localhost:5000/image", "2")),
        ("ghcr.io/a/b@sha256:abc", ("ghcr.io/a/b", "sha256:abc")),
    ],
)
def test_parse_repository_tag(image, expected):
    # The same results as docker.utils.parse_repository_tag in the docker SDK
    assert parse_repository_tag(image) == expected
