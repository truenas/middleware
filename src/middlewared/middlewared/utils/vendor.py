from enum import StrEnum
import json
import os

SENTINEL_FILE_PATH = "/data/.vendor"


class Vendors(StrEnum):
    """The set of possible vendor names in /data/.vendor"""
    TRUENAS_SCALE = "TrueNAS Scale"
    HEXOS = "HexOS"


def get_vendor() -> str | None:
    with open(SENTINEL_FILE_PATH, "r") as file:
        return json.load(file).get("name") or None  # Don't return an empty string.


def remove_vendor_file() -> None:
    os.remove(SENTINEL_FILE_PATH)


def is_vendored() -> bool:
    return os.path.isfile(SENTINEL_FILE_PATH)
