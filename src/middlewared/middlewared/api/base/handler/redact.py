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
from middlewared.api.base.validation import validate
from middlewared.service_exception import ValidationErrors

__all__ = ["dump_params", "redact"]


def dump_params(model: Any, args: list[Any]) -> list[Any]:
    """
    The arguments of a method call for the audit log and the job list. The secrets are hidden, and the defaults that the
    caller did not send are left out.

    :param model: model of the method arguments.
    :param args: a list of method args, which may be wrong.
    """
    sent = dict(zip([field.key for field in specs(model)], args))
    try:
        result = dump_sent(validate(model, sent), sent)
    except ValidationErrors:
        result = redact(model, sent)
    return [*result.values(), *args[len(sent) :]]


def dump_sent(value: Any, sent: Any) -> Any:
    """Like `dump`, without the defaults that are not in `sent`, which is what `value` was made from."""
    if isinstance(value, list):
        sent = sent if isinstance(sent, list) and len(sent) == len(value) else [None] * len(value)
        return [dump_sent(item, sent_item) for item, sent_item in zip(value, sent)]

    sent = sent if isinstance(sent, dict) else {}
    if isinstance(value, dict):
        return {key: dump_sent(item, sent.get(key)) for key, item in value.items()}
    if not is_model(value):
        return value

    result = dump(value)
    for field in specs(type(value)):
        item = getattr(value, field.name)
        if field.key not in result:
            continue
        if field.key not in sent and field.name not in sent and field.default and item == field.default():
            del result[field.key]
        elif Mark.SECRET not in field.marks:
            result[field.key] = dump_sent(item, sent.get(field.key, sent.get(field.name)))
    return result


def redact(type_: Any, value: Any) -> Any:
    """Hide the secrets of a value that may not be valid, and therefore cannot be made an object."""
    return redact_any([(type_, [])], value)


def redact_any(types: list[tuple[Any, list[Any]]], value: Any) -> Any:
    """Hide everything that is a secret in any of the types, each of which comes with its marks."""
    if value is None:
        return None

    models: list[Any] = []
    items: list[tuple[Any, list[Any]]] = []
    values: list[tuple[Any, list[Any]]] = []
    for type_, marks in types:
        type_, inner = unwrap(type_)
        marks = inner + marks
        members = alternatives(type_)
        if any(Mark.SECRET in more for more in (marks, *[more for _, more in members])):
            return SECRET_VALUE
        found = [member for member, _ in members if is_model(member)]
        if isinstance(value, dict) and found and (key := discriminator(marks)):
            # The tag can be anything, also something that is not hashable
            found = [model for tag, model in tagged(tuple(found), key).items() if tag == value.get(key)] or found
        models += found
        items += [(get_args(member)[0], []) for member, _ in members if get_origin(member) is list]
        values += [(get_args(member)[1], []) for member, _ in members if get_origin(member) is dict]

    if is_model(value):
        return dump(value)
    if isinstance(value, list) and items:
        return [redact_any(items, item) for item in value]
    if isinstance(value, dict) and models:
        return redact_fields(models, value)
    if isinstance(value, dict) and values:
        return {key: redact_any(values, item) for key, item in value.items()}
    return value


def redact_fields(models: list[Any], value: dict[str, Any]) -> dict[str, Any]:
    """A field that none of the models has is left out, because it can be a secret with a misspelled name."""
    result = {}
    for key, item in value.items():
        if found := [field for model in models for field in specs(model) if key in (field.key, field.name)]:
            result[key] = redact_any([(field.type, field.marks) for field in found], item)
    return result
