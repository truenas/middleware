from typing import Any, Self


class Undefined:
    # Pydantic copies defaults, and a copy would no longer be equal to `undefined`.
    def __copy__(self) -> Self:
        return self

    def __deepcopy__(self, memo: dict[int, Any]) -> Self:
        return self


undefined: Undefined = Undefined()
