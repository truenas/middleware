import errno
from typing import Any, Sequence

from middlewared.api.base.fields import specs
from middlewared.api.base.models import dump
from middlewared.api.base.validation import validate
from middlewared.service_exception import ValidationErrors

__all__ = ["accept_params"]


def accept_params(model: Any, args: Sequence[Any], *, dump_models: bool = True) -> list[Any]:
    """
    Validates the arguments of a method call, which are in the order of the fields of `model`, and adds the defaults.

    :param model: model of the method arguments.
    :param args: a list of method args.
    :param dump_models: return dicts instead of objects.
    :return: a validated list of method args.
    """
    fields = specs(model)
    if len(args) > len(fields):
        verrors = ValidationErrors()
        verrors.add("", f"Too many arguments (expected {len(fields)}, found {len(args)})", errno.EINVAL)
        raise verrors

    result = validate(model, {field.key: arg for field, arg in zip(fields, args)}, private=False)
    values = [getattr(result, field.name) for field in fields]
    return dump(values, secrets=True) if dump_models else values
