"""Checks data against the type annotations of a model."""

from collections.abc import Callable
from contextvars import ContextVar
import functools
import re
from typing import Any, Literal, TypeAliasType, Union, get_args, get_origin, overload

from middlewared.service_exception import ValidationErrors
from middlewared.utils.lang import undefined

from .fields import (
    Before,
    JsonSchemaExtra,
    Limits,
    Mark,
    OneOf,
    discriminator,
    is_model,
    specs,
    tagged,
    union_members,
    unwrap,
)

__all__ = ["Invalid", "validate"]

type Check = Callable[[Any], Any]

MAX_LENGTH = 1024
"""Of a string that does not set its own limit"""
NUMBERS = {int: ("integer", (int,)), float: ("number", (int, float)), bool: ("boolean", (bool,))}
NAMES = {dict: "dictionary"}

private_allowed: ContextVar[bool] = ContextVar("private_allowed", default=True)


class Invalid(Exception):
    def __init__(self, errors: list[tuple[tuple[Any, ...], str]]):
        """:param errors: the path to each wrong value, and the message"""
        self.errors = errors


def invalid(message: str) -> Invalid:
    return Invalid([((), message)])


@overload
def validate[T](type_: type[T], data: Any, *, private: bool = True) -> T: ...


@overload
def validate(type_: Any, data: Any, *, private: bool = True) -> Any: ...


def validate(type_: Any, data: Any, *, private: bool = True) -> Any:
    """
    Make an object of `type_` from `data`. Raises `ValidationErrors` if `data` does not fit.

    :param type_: a model, or any other type
    :param private: whether `data` may set `Private` fields
    """
    token = private_allowed.set(private)
    try:
        return checker(type_, [])(data)
    except Invalid as e:
        verrors = ValidationErrors()
        for path, message in e.errors:
            verrors.add(".".join(map(str, path)), message)
        raise verrors from None
    finally:
        private_allowed.reset(token)


def check_object(value: Any) -> None:
    """Runs when a model is called. A default is not checked."""
    given = {}
    for spec in specs(type(value)):
        item = getattr(value, spec.name)
        if spec.default is None or item != spec.default():
            given[spec.name] = item
    value.__dict__.update(validate(type(value), given).__dict__)


def unchecked_object(cls: Any, data: dict[str, Any]) -> Any:
    """An object of `data` that is known to be good, or that may be incomplete. A missing field is `undefined`."""
    result = object.__new__(cls)
    for spec in specs(cls):
        default = spec.default() if spec.default else undefined
        setattr(result, spec.name, data.get(spec.key, data.get(spec.name, default)))
    return result


def checks(cls: Any) -> list[tuple[Any, Check]]:
    """Every field of a model with the function that checks it."""
    if "_checks" not in cls.__dict__:
        cls._checks = [(spec, checker(spec.type, spec.marks)) for spec in specs(cls)]
    return cls._checks  # type: ignore[no-any-return]


def check_model(cls: Any, data: Any) -> Any:
    if isinstance(data, cls):
        return data
    if not isinstance(data, dict):
        raise invalid(f"Input should be a valid dictionary or instance of {cls.__name__}")
    if callable(getattr(cls, "prepare", None)):
        data = call(cls.prepare, data)

    values: dict[str, Any] = {}
    errors, known = [], set()
    for spec, check in checks(cls):
        key = spec.key if spec.key in data else spec.name
        known.add(key)
        try:
            if key in data:
                if Mark.PRIVATE in spec.marks and not private_allowed.get():
                    # A method may forward its own arguments to another one, and these have the default
                    if spec.default is None or data[key] != spec.default():
                        raise invalid("Extra inputs are not permitted")
                values[spec.name] = check(data[key])
            elif spec.default:
                values[spec.name] = spec.default()
            else:
                raise invalid("Field required")
        except Invalid as e:
            errors += [((spec.key, *path), message) for path, message in e.errors]
    if unknown := [key for key in data if key not in known]:
        if cls._unknown == "keep":
            values |= {key: data[key] for key in unknown}
        elif cls._unknown == "reject":
            errors += [((key,), "Extra inputs are not permitted") for key in unknown]
    if errors:
        raise Invalid(errors)

    result = object.__new__(cls)
    result.__dict__.update(values)
    if callable(getattr(cls, "verify", None)):
        call(cls.verify, result)
    return result


def call(function: Check, value: Any) -> Any:
    """Call a function that raises `ValueError`, or fails an `assert`, when the value is wrong."""
    try:
        return function(value)
    except ValueError as e:
        raise invalid(f"Value error, {e}")
    except AssertionError as e:
        raise invalid(f"Assertion failed, {e}")


def checker(type_: Any, marks: list[Any]) -> Check:
    """Make the function that checks a value of a type."""
    type_, inner = unwrap(type_)
    marks = inner + marks
    before = [mark.function for mark in reversed(marks) if isinstance(mark, Before)]
    after = [mark for mark in marks if callable(mark)]
    rest = [mark for mark in marks if not callable(mark) and not isinstance(mark, Before)]
    if unknown := [mark for mark in rest if not isinstance(mark, (JsonSchemaExtra, Limits, Mark, OneOf))]:
        raise TypeError(f"{type_}: cannot check {unknown}")

    if type(None) in (members := union_members(type_)):
        value_type: Any = Union[tuple(member for member in members if member is not type(None))]
        check: Check = functools.partial(check_optional, checker(value_type, rest))
    elif members:
        key = discriminator(marks)
        check = check_tagged(members, key) if key else check_union(members, rest)
    else:
        check = check_type(type_, rest)

    for function in before:
        check = functools.partial(lambda then, first, value: then(call(first, value)), check, function)
    for function in after:
        check = functools.partial(lambda first, then, value: call(then, first(value)), check, function)
    return check


def check_optional(check: Check, value: Any) -> Any:
    return None if value is None else check(value)


def check_type(type_: Any, marks: list[Any]) -> Check:
    found = [vars(mark) for mark in marks if isinstance(mark, Limits)]
    given: dict[str, Any] = {key: value for item in found for key, value in item.items() if value is not None}
    limits = Limits(**given)
    origin, args = get_origin(type_) or type_, get_args(type_)
    if type_ is Any:
        return lambda value: value
    if is_model(type_):
        return functools.partial(check_model, type_)
    if isinstance(type_, TypeAliasType):
        return checker(type_.__value__, marks)
    if origin is Literal:
        return functools.partial(check_literal, args)
    if origin is tuple and args:
        return functools.partial(check_tuple, [checker(arg, []) for arg in args])
    if origin in (list, set):
        return functools.partial(check_list, origin, checker(args[0], []) if args else None, limits)
    if origin is dict and args:
        return functools.partial(check_dict, checker(args[0], []), checker(args[1], []))
    if type_ is str:
        pattern = re.compile(re.sub(r"(?<!\\)\$$", r"\\Z", limits.pattern)) if limits.pattern else None
        return functools.partial(check_str, limits, pattern, Mark.MULTILINE in marks)
    if type_ in NUMBERS:
        return functools.partial(check_number, *NUMBERS[type_], type_ is bool, limits)
    return functools.partial(check_instance, type_, NAMES.get(type_, type_.__name__))


def check_instance(type_: Any, name: str, value: Any) -> Any:
    if not isinstance(value, type_):
        raise invalid("Input should be None" if type_ is type(None) else f"Input should be a valid {name}")
    return value


def check_str(limits: Limits, pattern: re.Pattern[str] | None, multiline: bool, value: Any) -> str:
    if not isinstance(value, str):
        raise invalid("Input should be a valid string")
    longest = MAX_LENGTH if limits.max_length is None else limits.max_length
    if len(value) > longest:
        raise invalid(f"String should have at most {plural(longest, 'character')}")
    if limits.min_length and len(value) < limits.min_length:
        raise invalid(f"String should have at least {plural(limits.min_length, 'character')}")
    if pattern and not pattern.search(value):
        raise invalid(f"String should match pattern '{limits.pattern}'")
    if not multiline and ("\n" in value or "\r" in value):
        raise invalid("Value error, Line breaks are not allowed")
    return str.__str__(value)  # a member of an enum becomes a plain string


def plural(count: int, name: str) -> str:
    return f"{count} {name}{'s' * (count != 1)}"


def check_number(name: str, accepted: tuple[Any, ...], is_bool: bool, limits: Limits, value: Any) -> Any:
    if not isinstance(value, accepted) or isinstance(value, bool) is not is_bool:
        raise invalid(f"Input should be a valid {name}")
    if limits.ge is not None and value < limits.ge:
        raise invalid(f"Input should be greater than or equal to {limits.ge}")
    if limits.gt is not None and value <= limits.gt:
        raise invalid(f"Input should be greater than {limits.gt}")
    if limits.le is not None and value > limits.le:
        raise invalid(f"Input should be less than or equal to {limits.le}")
    if limits.lt is not None and value >= limits.lt:
        raise invalid(f"Input should be less than {limits.lt}")
    return value


def check_literal(allowed: tuple[Any, ...], value: Any) -> Any:
    for item in allowed:
        if item == value and (isinstance(item, bool) or not isinstance(value, bool)):
            return item
    *first, last = map(repr, allowed)
    raise invalid(f"Input should be {', '.join(first) + ' or ' if first else ''}{last}")


def check_items(pairs: list[tuple[Any, Any, Check]]) -> list[Any]:
    """:param pairs: for each item, what to call it in an error, the value, and the function that checks it"""
    result, errors = [], []
    for key, item, check in pairs:
        try:
            result.append(check(item))
        except Invalid as e:
            errors += [((key, *path), message) for path, message in e.errors]
    if errors:
        raise Invalid(errors)
    return result


def check_list(type_: Any, check: Check | None, limits: Limits, value: Any) -> Any:
    name = type_.__name__
    if not isinstance(value, type_):
        raise invalid(f"Input should be a valid {name}")
    if check:
        value = type_(check_items([(i, item, check) for i, item in enumerate(value)]))
    if limits.min_length is not None and len(value) < limits.min_length:
        limit = f"at least {plural(limits.min_length, 'item')}"
    elif limits.max_length is not None and len(value) > limits.max_length:
        limit = f"at most {plural(limits.max_length, 'item')}"
    else:
        return value
    raise invalid(f"{name.title()} should have {limit} after validation, not {len(value)}")


def check_tuple(items: list[Check], value: Any) -> Any:
    if not isinstance(value, tuple) or len(value) != len(items):
        raise invalid(f"Input should be a valid tuple of {plural(len(items), 'item')}")
    return tuple(check_items([(i, item, check) for i, (item, check) in enumerate(zip(value, items))]))


def check_dict(key_check: Check, value_check: Check, value: Any) -> Any:
    if not isinstance(value, dict):
        raise invalid("Input should be a valid dictionary")
    keys = check_items([(key, key, key_check) for key in value])
    return dict(zip(keys, check_items([(key, item, value_check) for key, item in value.items()])))


def check_union(members: tuple[Any, ...], marks: list[Any]) -> Check:
    """Any member that accepts the value, and the one that knows most of its fields if there are several."""
    options = [(unwrap(member)[0], checker(member, marks)) for member in members]

    def check(value: Any) -> Any:
        best: tuple[int, Any] | None = None
        errors: dict[tuple[Any, ...], list[str]] = {}
        for member, member_check in options:
            try:
                result = member_check(value)
            except Invalid as e:
                for path, message in e.errors:
                    errors.setdefault((member.__name__, *path) if is_model(member) else path, []).append(message)
                continue
            if not is_model(result) or not isinstance(value, dict):
                return result
            score = sum(spec.key in value for spec in specs(type(result)))
            if best is None or score > best[0]:
                best = score, result
        if best:
            return best[1]
        raise Invalid([(path, " or ".join(messages)) for path, messages in errors.items()])

    return check


def check_tagged(members: tuple[Any, ...], key: str) -> Check:
    """The member whose `key` field has the same value."""

    def check(value: Any) -> Any:
        if isinstance(value, members):
            return value
        if not isinstance(value, dict):
            raise invalid("Input should be a valid dictionary")
        if key not in value:
            raise Invalid([((key,), "Field required")])
        models = tagged(members, key)
        if (tag := value[key]) is undefined or not isinstance(tag, (str, int)) or tag not in models:
            expected = ", ".join(repr(getattr(name, "value", name)) for name in models)
            raise invalid(f"Input tag '{tag}' found using '{key}' does not match any of the expected tags: {expected}")
        try:
            return check_model(models[tag], value)
        except Invalid as e:
            raise Invalid([((getattr(tag, "value", tag), *path), message) for path, message in e.errors])

    return check
