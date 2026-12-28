from collections.abc import Iterable, Mapping
import re
from typing import Any

INVALID_CHARACTERS = r'#=;"\{}'
SCST_WHITESPACE = re.compile(r"[ \t\n\v\f\r]+")


def invalid_characters(value: str) -> list[str]:
    return [ch for ch in INVALID_CHARACTERS if ch in value]


def has_whitespace_or_control(value: str) -> bool:
    return any(ch.isspace() or not ch.isprintable() for ch in value)


def scst_loads_chap_account(user: str | None, secret: str | None) -> bool:
    """
    Whether SCST loads this CHAP account as written to scst.conf.

    pyscstadmin splits the file with `str.splitlines()`, a line at `=` and a value at `;`, then strips the value.
    iscsi-scstd stops at a NUL, takes the first two words and needs a secret of at least 12 bytes.
    """
    if not (user and user.strip() and secret and secret.strip()):
        return False
    account = f"{user} {secret}"
    if account.splitlines() != [account] or any(ch in account for ch in "=;\0"):
        return False
    words = SCST_WHITESPACE.split(account.strip())
    return len(words) == 2 and len(words[1].encode()) >= 12


def chap_unusable(groups: Iterable[Mapping[str, Any]], auths_by_tag: Mapping[int, list[dict[str, Any]]]) -> bool:
    """Whether a target with these groups is set to use CHAP while SCST can load none of its accounts."""
    tags = {group["auth"] for group in groups if group["authmethod"] != "NONE"}
    for tag in tags:
        for auth in auths_by_tag.get(tag, []):
            if scst_loads_chap_account(auth["user"], auth["secret"]):
                return False
    return bool(tags)
