import contextlib
import typing

from .call import call
from .poll import poll
from .ssh import ssh

__all__ = ['file_exists_and_perms_check', 'wait_for_device']


def file_exists_and_perms_check(file_path: str, options: typing.Optional[dict] = None):
    options = options or {}
    options.setdefault('type', 'FILE')
    with contextlib.suppress(Exception):
        file_info = call('filesystem.stat', file_path)
        return all(file_info.get(k) == options[k] for k in options)

    return False


def wait_for_device(path: str, timeout: int = 20) -> None:
    """Return once udev has created the device node `path`."""
    poll(
        lambda: ssh(f"test -e {path} && echo yes || echo no").strip(),
        condition=lambda value: value == "yes",
        timeout=timeout,
        message=f"{path!r} never appeared",
        interval=0.1,
    )
