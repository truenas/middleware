"""
API models are dataclasses. Three functions work with them:

    validate(SSHUpdate, {"tcpport": 22})    makes an object from a dict, or raises `ValidationErrors`
    dump(ssh)                               makes a dict from an object, with the secrets hidden
    json_schema(SSHUpdate)                  describes the model

An object is always valid: calling a model, like `SSHOptions(force=True)`, checks the values too.
"""

from collections.abc import Callable, Container
import copy
import dataclasses
from dataclasses import MISSING
import functools
import inspect
from typing import Any, Literal, Union, dataclass_transform, get_type_hints, overload

from middlewared.utils.lang import undefined

from .fields import SECRET_VALUE, Field, Mark, is_model, specs
from .validation import check_object

__all__ = [
    "added_event_model",
    "changed_event_model",
    "dump",
    "model",
    "query_result",
    "query_result_from_item",
    "query_result_item",
    "removed_event_model",
    "single_argument_args",
    "single_argument_result",
    "updated",
]


@dataclass_transform(kw_only_default=True, field_specifiers=(Field,))
def model(
    cls: Any = None,
    /,
    *,
    update: bool = False,
    omit: tuple[str, ...] = (),
    unknown: Literal["reject", "keep", "ignore"] | None = None,
) -> Any:
    """
    Make a class an API model.

    :param update: every field may be left out, and is `undefined` then
    :param omit: fields of the parent that this model does not have
    :param unknown: what to do with a field that the model does not have. The default is that of the parent, or `reject`
    """
    if cls is None:
        return functools.partial(model, update=update, omit=omit, unknown=unknown)

    inherited: dict[str, Any] = {}
    hints: dict[str, Any] = {}
    for base in reversed(cls.__mro__[1:]):
        if is_model(base):
            inherited |= base.__dataclass_fields__
            hints |= get_type_hints(base, include_extras=True)

    annotations = inspect.get_annotations(cls)
    own = list(annotations)
    for name in [*inherited, *own] if update else [*omit, *own]:
        field = cls.__dict__.get(name, MISSING) if name in own else inherited[name]
        if not isinstance(field, dataclasses.Field):
            field = Field(default=field)
        metadata = dict(field.metadata)
        if name in inherited:
            metadata["description"] = metadata["description"] or inherited[name].metadata["description"]
        default, factory = field.default, field.default_factory
        if update or name in omit:
            default, factory = undefined, MISSING
        # A field that does not belong to `__init__` is one that the model does not have
        init = name not in omit and (name in own or field.init)
        setattr(cls, name, dataclasses.field(default=default, default_factory=factory, init=init, metadata=metadata))
        annotations.setdefault(name, hints.get(name))

    cls.__annotations__ = annotations
    cls.__repr__ = lambda self: f"{type(self).__name__}({dump(self)})"
    cls.__post_init__ = check_object
    cls._unknown = unknown or getattr(cls, "_unknown", "reject")
    return dataclasses.dataclass(kw_only=True, repr=False)(cls)


@overload
def dump(
    value: list[Any], *, secrets: bool = False, exclude: Container[str] = (), exclude_none: bool = False
) -> list[Any]: ...


@overload
def dump(
    value: Any, *, secrets: bool = False, exclude: Container[str] = (), exclude_none: bool = False
) -> dict[str, Any]: ...


def dump(value: Any, *, secrets: bool = False, exclude: Container[str] = (), exclude_none: bool = False) -> Any:
    """
    Make a dict from an API object. Fields without a value are left out.

    :param secrets: show the secrets
    :param exclude: fields of `value` to leave out
    :param exclude_none: leave out every field that is `None`
    """
    if is_model(value):
        result: dict[str, Any] = {}
        values = dict(value.__dict__)
        for spec in specs(type(value)):
            item = values.pop(spec.name)
            if item is undefined or spec.metadata["exclude"] or spec.name in exclude or (exclude_none and item is None):
                continue
            if Mark.SECRET in spec.marks and not secrets:
                result[spec.key] = SECRET_VALUE
            else:
                result[spec.key] = dump(item, secrets=secrets, exclude_none=exclude_none)
        return result | {key: item for key, item in values.items() if key not in exclude}
    if isinstance(value, (list, set, tuple)):
        return type(value)([dump(item, secrets=secrets, exclude_none=exclude_none) for item in value])
    if isinstance(value, dict):
        return {key: dump(item, secrets=secrets, exclude_none=exclude_none) for key, item in value.items()}
    return value


def updated[T](old: T, new: Any = None, /, **values: Any) -> T:
    """
    Copy of `old` with every field that `new` has a value for, and with `values`.

    The result is not checked: an update can have another type than the entry, like an ID instead of an object.
    """
    result = copy.copy(old)
    for spec in specs(type(old)):
        value = values.pop(spec.name, getattr(new, spec.name, undefined))
        if value is not undefined:
            setattr(result, spec.name, value)
    if values:
        raise TypeError(f"{type(old).__name__} has no field {', '.join(values)}")
    return result


# ---- models made from other models


def make_model(name: str, module: str, fields: dict[str, Any], **options: Any) -> Any:
    """
    :param fields: the type of each field, or a tuple of the type and its `Field`
    :param options: see `model`
    """
    namespace: dict[str, Any] = {"__module__": module, "__annotations__": {}}
    for key, value in fields.items():
        namespace["__annotations__"][key], namespace[key] = value if isinstance(value, tuple) else (value, Field())
    return model(type(name, (), namespace), **options)


def single_argument_args(name: str) -> Callable[[Any], Any]:
    """
    Class decorator for the arguments of a method that accepts a single dictionary. The result is a model with the same
    name that has one field, `name`, which is the decorated class.
    """

    def wrapper(cls: Any) -> Any:
        required = any(field.default is field.default_factory is MISSING for field in dataclasses.fields(cls))
        factory = MISSING if required else cls
        field = Field(default_factory=factory, api_name=name, description=f"{cls.__name__} parameters.")
        return make_model(cls.__name__, cls.__module__, {name.replace("-", "_"): (cls, field)})

    return wrapper


def single_argument_result(type_: Any, name: str | None = None) -> Any:
    """
    Class decorator for the result of a method that returns a dictionary. Also makes the result model called `name` from
    any other type.
    """
    name = name or type_.__name__
    module = inspect.getmodule(inspect.stack()[1][0])
    field = Field(description=f"{name} return fields.")
    return make_model(name, module.__name__ if module else __name__, {"result": (type_, field)})


def query_result_item(entry: Any) -> Any:
    """An entry that may miss any of its fields, because a query can select some of them."""
    if "_query_result_item" not in entry.__dict__:
        name = entry.__name__.removesuffix("Entry") + "QueryResultItem"
        entry._query_result_item = model(update=True)(type(name, (entry,), {"__module__": entry.__module__}))
        entry._query_result_item._entry = entry
    return entry._query_result_item


def query_result(entry: Any, name: str | None = None) -> Any:
    return query_result_from_item(
        query_result_item(entry), name or entry.__name__.removesuffix("Entry") + "QueryResult"
    )


def query_result_from_item(item: Any, name: str) -> Any:
    entry: Any = item._entry
    result: Any = Union[list[entry], entry, list[item], item, int]
    return make_model(name, item.__module__, {"result": result})


EVENT_MODEL_SUFFIXES: dict[str, str] = {"ADDED": "AddedEvent", "CHANGED": "ChangedEvent", "REMOVED": "RemovedEvent"}


def event_model(name: str, module: str, event_type: str, id_: Any = None, fields: Any = None) -> Any:
    """
    Model of one collection event frame.

    The frame carries `id` when `id_` is given and, unless it is a `REMOVED` event, `fields`.
    """
    attrs: dict[str, Any] = {}
    if id_ is not None:
        attrs["id"] = id_
    if event_type != "REMOVED":
        attrs["fields"] = fields
    return make_model(name, module, attrs)


def _entry_event_model(entry: Any, event_type: str) -> Any:
    return event_model(
        entry.__name__.removesuffix("Entry") + EVENT_MODEL_SUFFIXES[event_type],
        entry.__module__,
        event_type,
        next(spec.type for spec in specs(entry) if spec.name == "id"),
        entry,
    )


added_event_model = functools.partial(_entry_event_model, event_type="ADDED")
changed_event_model = functools.partial(_entry_event_model, event_type="CHANGED")
removed_event_model = functools.partial(_entry_event_model, event_type="REMOVED")
