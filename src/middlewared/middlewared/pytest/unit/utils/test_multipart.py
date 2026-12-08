import email.parser
import email.policy
import io

import pytest

from middlewared.utils.multipart import CHUNK_SIZE, MultipartBody

# Longer than one chunk, so the body reads the file more than one time.
CONTENT = b"0123456789" * (CHUNK_SIZE // 5)


def parse(body):
    raw = b"".join(body)
    msg = email.parser.BytesParser(policy=email.policy.HTTP).parsebytes(
        f"Content-Type: {body.content_type}\r\n\r\n".encode() + raw
    )
    parts = {}
    for part in msg.iter_parts():
        parts[part.get_param("name", header="content-disposition")] = (
            part.get_filename(),
            part.get_payload(decode=True),
        )
    return raw, parts


@pytest.mark.parametrize("size", [len(CONTENT), None])
def test_body_is_valid_multipart(size):
    body = MultipartBody({"ticketnum": 42, "token": None}, "file", 'debug "1".txz', io.BytesIO(CONTENT), size)
    raw, parts = parse(body)
    assert body.len == (len(raw) if size else None)
    assert parts == {
        "ticketnum": (None, b"42"),
        "file": ("debug %221%22.txz", CONTENT),
    }


def test_size_bounds_the_file():
    grown = MultipartBody({}, "file", "db", io.BytesIO(b"abcdef"), 3)
    raw, parts = parse(grown)
    assert len(raw) == grown.len
    assert parts == {"file": ("db", b"abc")}

    with pytest.raises(OSError, match="became smaller"):
        b"".join(MultipartBody({}, "file", "db", io.BytesIO(b"abc"), 10))
