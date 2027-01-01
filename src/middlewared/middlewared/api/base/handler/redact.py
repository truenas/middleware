from typing import Any, get_args, get_origin

from middlewared.api.base.fields import (
    SECRET_VALUE,
    Mark,
    alternatives,
    discriminator,
    is_model,
    specs,
    tagged,
    unwrap,
)
from middlewared.api.base.models import dump

__all__ = ["dump_params", "redact"]


def dump_params(model: Any, args: list[Any]) -> list[Any]:
    """
    The arguments of a method call as the caller sent them, with the secrets hidden.

    :param model: model of the method arguments.
    :param args: a list of method args, which may be wrong.
    """
    values = dict(zip([field.key for field in specs(model)], args))
    return [*redact(model, values).values(), *args[len(values) :]]


def redact(type_: Any, value: Any, marks: list[Any] = []) -> Any:
    """Hide the secrets of a value that may not be valid, and therefore cannot be made an object."""
    if value is None:
        return None
    type_, inner = unwrap(type_)
    marks = inner + marks
    if Mark.SECRET in marks:
        return SECRET_VALUE
    if is_model(value):
        return dump(value)

    members = [member for member, _ in alternatives(type_)]
    if isinstance(value, (list, dict)):
        for member in members:
            args = get_args(member)
            if args and get_origin(member) is list and isinstance(value, list):
                return [redact(args[0], item) for item in value]
            if args and get_origin(member) is dict and isinstance(value, dict):
                return {key: redact(args[1], item) for key, item in value.items()}

    if isinstance(value, dict) and (models := [member for member in members if is_model(member)]):
        if key := discriminator(marks):
            # The tag can be anything, also something that is not hashable
            models = [model for tag, model in tagged(tuple(models), key).items() if tag == value.get(key)] or models
        return redact_fields(models, value)
    return value


def redact_fields(models: list[Any], value: dict[str, Any]) -> dict[str, Any]:
    """Hide everything that is a secret in any of the models. A field that none of them has is left out."""
    result = {}
    for key, item in value.items():
        if found := [field for model in models for field in specs(model) if key in (field.key, field.name)]:
            redacted = [redact(field.type, item, field.marks) for field in found]
            result[key] = next((other for other in redacted if other != item), item)
    return result
