from typing import Annotated

from ..fields import JsonSchemaExtra

__all__ = ['UniqueList']


def _validate_unique_list[T](v: list[T]) -> list[T]:
    """Raise `ValueError` if any item in `v` is equal to any other item in `v`."""
    # Use equals comparison instead of `set` to support unhashable types like models.
    for i in range(len(v)):
        for j in range(i + 1, len(v)):
            if v[i] == v[j]:
                raise ValueError('List must be unique')
    return v


type UniqueList[T] = Annotated[list[T], _validate_unique_list, JsonSchemaExtra(uniqueItems=True)]
