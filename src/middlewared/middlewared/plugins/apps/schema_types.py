import os
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

from middlewared.api.base import Before, IPvAnyAddress, Multiline

__all__ = ["URI", "AbsolutePath", "Boolean", "HostPath", "IPvAnyAddress", "Integer", "String", "length_check"]

# Catalog questions are older than our API models, and their values were never checked as strictly: `"8080"` is an
# integer, and a string may have line breaks.
BOOLEANS = {
    **dict.fromkeys(("0", "off", "f", "false", "n", "no"), False),
    **dict.fromkeys(("1", "on", "t", "true", "y", "yes"), True),
}


def _convert_integer(value: Any) -> Any:
    if isinstance(value, bool) or isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            raise ValueError("Input should be a valid integer, unable to parse string as an integer")
    return value


def _convert_boolean(value: Any) -> Any:
    if isinstance(value, (str, int, float)):
        return BOOLEANS.get(str(value).lower(), value)
    return value


def _validate_absolute_path(value: str) -> str:
    if value == "":
        return value

    if not os.path.isabs(value):
        raise ValueError("Path must be absolute")

    return os.path.normpath(value.rstrip("/"))


def _validate_host_path(value: str) -> str:
    """
    Validate that a host path exists
    """
    if value == "":
        return value

    if not os.path.exists(value):
        raise ValueError("Path does not exist")

    return str(value)


def _validate_uri(value: str) -> str:
    url = urlsplit(value)
    if not url.scheme:
        raise ValueError("Input should be a valid URL")
    if url.scheme in ("http", "https", "ws", "wss", "ftp") and not url.path:
        return url._replace(path="/").geturl()
    return url.geturl()


def length_check(min_length: int | None, max_length: int | None) -> Before:
    """Check the length of a value before its type"""

    def validate_length(v: Any) -> Any:
        if isinstance(v, str):
            if min_length is not None and len(v) < min_length:
                raise ValueError(f"Value should have at least {min_length} items")
            if max_length is not None and len(v) > max_length:
                raise ValueError(f"Value should have at most {max_length} items")
        return v

    return Before(validate_length)


Integer = Annotated[int, Before(_convert_integer)]
Boolean = Annotated[bool, Before(_convert_boolean)]
String = Multiline[str]
AbsolutePath = Annotated[String, _validate_absolute_path]
HostPath = Annotated[String, _validate_host_path]
URI = Literal[""] | Annotated[String, _validate_uri]
