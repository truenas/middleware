from typing import Any


class Undefined:
    def __reduce__(self) -> str:
        return "undefined"  # a copy, also one in another process, is the same object


undefined: Any = Undefined()
"""Value of a field that was left out. Any field can have it, whatever its type."""
