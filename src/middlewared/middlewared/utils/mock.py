from collections.abc import Sequence
from typing import Any, get_args, get_origin

from middlewared.api.base.fields import alternatives, is_model, specs
from middlewared.api.base.validation import unchecked_object, validate


def mock_args_match(args: list[Any] | None, params: Sequence[Any]) -> bool:
    """Check whether the arguments a mock was registered for match the call arguments.

    New style methods receive API objects, whereas mocks are always registered with JSON arguments.
    """
    if args is None or len(args) != len(params):
        return False

    return all(
        (validate(type(param), arg) if is_model(param) else arg) == param
        for arg, param in zip(args, params)
    )


def coerce_mock_result(result: Any, return_type: Any) -> Any:
    """Convert the dicts of a mock result to API objects, which methods of generic services return.

    :param return_type: from `get_mock_return_type`.
    """
    for type_, _ in alternatives(return_type):
        if is_model(type_) and isinstance(result, dict):
            return unchecked_object(type_, result)
        if get_origin(type_) is list and isinstance(result, list) and is_model(item := get_args(type_)[0]):
            return [unchecked_object(item, value) if isinstance(value, dict) else value for value in result]
        if get_origin(type_) is dict and isinstance(result, dict) and is_model(item := get_args(type_)[1]):
            return {
                key: unchecked_object(item, value) if isinstance(value, dict) else value
                for key, value in result.items()
            }

    return result


def get_mock_return_type(serviceobj: Any, methodobj: Any) -> Any:
    """The type of the result, if the method returns API objects. That is only so for generic services."""
    if not getattr(getattr(serviceobj, '_config', None), 'generic', False):
        return None
    if not hasattr(methodobj, 'new_style_returns'):
        return None

    return specs(methodobj.new_style_returns)[0].type
