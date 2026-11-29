import contextlib
from dataclasses import dataclass

from .ssh import ssh

__all__ = ["capture_middleware_log"]


@dataclass
class CapturedMiddlewareLog:
    text: str = ""


@contextlib.contextmanager
def capture_middleware_log():
    """Capture what middlewared writes to its log while the block runs. `text` is set once the block exits.
    Log rotation during capture is currently a non-issue."""
    log_before = ssh("cat /var/log/middlewared.log")
    log = CapturedMiddlewareLog()
    try:
        yield log
    finally:
        log.text = ssh("cat /var/log/middlewared.log")[len(log_before) :]
