"""What a field of a model can say about its value, besides the type."""

from collections.abc import Callable
import copy
import dataclasses
from dataclasses import MISSING, dataclass
import enum
import functools
import types
from typing import Annotated, Any, Literal, TypeAliasType, Union, get_args, get_origin, get_type_hints

from middlewared.utils.lang import undefined

__all__ = [
    "Before",
    "Field",
    "FullAdmin",
    "JsonSchemaExtra",
    "Limits",
    "Multiline",
    "NotRequired",
    "OneOf",
    "Private",
    "SECRET_VALUE",
    "Secret",
    "is_model",
]

SECRET_VALUE = "********"
FULL_ADMIN_RULE = "Only a user with the `FULL_ADMIN` role may set or change this field."
NotRequired = undefined
"""The default of a field that is left out when it has no value."""


class Mark(enum.Enum):
    SECRET = enum.auto()
    PRIVATE = enum.auto()
    FULL_ADMIN = enum.auto()
    MULTILINE = enum.auto()


type Secret[T] = Annotated[T, Mark.SECRET]
"""Hidden by `dump`. Must be the whole field: `Secret[str | None]`, not `Secret[str] | None`."""
type Private[T] = Annotated[T, Mark.PRIVATE]
"""Only middleware may set it. For a caller, the field does not exist."""
type FullAdmin[T] = Annotated[T, Mark.FULL_ADMIN]
"""Only a user with the `FULL_ADMIN` role may set or change it."""
type Multiline[T] = Annotated[T, Mark.MULTILINE]
"""A string that may have line breaks. Every other string rejects them."""


@dataclass(frozen=True, kw_only=True)
class Limits:
    ge: float | None = None
    gt: float | None = None
    le: float | None = None
    lt: float | None = None
    min_length: int | None = None
    max_length: int | None = None
    pattern: str | None = None


@dataclass(frozen=True)
class OneOf:
    """Name of the field that selects the member of a union."""

    key: str


@dataclass(frozen=True)
class Before:
    """A function that changes the value before its type is checked. A plain function in `Annotated` runs after that."""

    function: Callable[[Any], Any]


class JsonSchemaExtra:
    """More keys for the JSON schema of a type."""

    def __init__(self, **extra: Any) -> None:
        self.extra = extra


def Field(
    *,
    default: Any = MISSING,
    default_factory: Any = MISSING,
    description: str = "",
    examples: list[Any] | None = None,
    api_name: str | None = None,
    discriminator: str | None = None,
    exclude: bool = False,
    hidden: bool = False,
    **limits: Any,
) -> Any:
    """
    :param api_name: name of the field in the API, when it cannot be a name in Python
    :param discriminator: name of the field that selects the member of a union
    :param exclude: the field is accepted, but `dump` leaves it out
    :param hidden: the field is accepted, but the JSON schema leaves it out
    :param limits: see `Limits`
    """
    if default is not MISSING and type(default).__hash__ is None:
        default, default_factory = MISSING, functools.partial(copy.deepcopy, default)
    marks: list[Any] = [Limits(**limits)] if limits else []
    if discriminator:
        marks.append(OneOf(discriminator))
    return dataclasses.field(
        default=default,
        default_factory=default_factory,
        metadata={
            "description": description,
            "examples": examples,
            "api_name": api_name,
            "exclude": exclude,
            "hidden": hidden,
            "marks": marks,
        },
    )


def is_model(value: Any) -> bool:
    """Whether `value` is a model, or an object of one."""
    return hasattr(value if isinstance(value, type) else type(value), "_unknown")


@dataclass(slots=True, kw_only=True)
class Spec:
    """A field of a model with its type taken apart."""

    name: str
    key: str
    """Name of the field in the API"""
    type: Any
    marks: list[Any]
    """Everything that `Annotated` and the markers add to the type"""
    default: Callable[[], Any] | None
    metadata: Any


def specs(cls: Any) -> list[Spec]:
    """Every field of a model."""
    if "_specs" not in cls.__dict__:
        hints = get_type_hints(cls, include_extras=True)
        result = []
        for field in dataclasses.fields(cls):
            if field.init:
                type_, marks = unwrap(hints[field.name])
                if secret_inside(type_):
                    raise TypeError(f"{cls.__name__}.{field.name}: make the whole field a `Secret`, or `dump` shows it")
                default: Any = None
                if field.default_factory is not MISSING:
                    default = field.default_factory
                elif field.default is not MISSING:
                    default = functools.partial(lambda value: value, field.default)
                result.append(
                    Spec(
                        name=field.name,
                        key=field.metadata["api_name"] or field.name,
                        type=type_,
                        marks=marks + field.metadata["marks"],
                        default=default,
                        metadata=field.metadata,
                    )
                )
        cls._specs = result  # other threads must not see a part of it
    return cls._specs  # type: ignore[no-any-return]


def unwrap(type_: Any) -> tuple[Any, list[Any]]:
    """Split a type into the plain type and everything that `Annotated` and the markers add to it."""
    marks: list[Any] = []
    while True:
        origin = get_origin(type_)
        if isinstance(origin, TypeAliasType):
            type_ = origin.__value__[get_args(type_)]
        elif isinstance(type_, TypeAliasType) and unwrap(type_.__value__)[1]:
            type_ = type_.__value__  # a name for a type with markers, any other name is kept for the JSON schema
        elif origin is Annotated:
            type_, *more = get_args(type_)
            marks = more + marks
        else:
            return type_, marks


def secret_inside(type_: Any) -> bool:
    """Whether a part of the type is a `Secret`, which `dump` does not see."""
    if isinstance(type_, TypeAliasType):
        return secret_inside(type_.__value__)
    parts = [] if get_origin(type_) is Literal else [unwrap(part) for part in get_args(type_)]
    return any(Mark.SECRET in marks or secret_inside(part) for part, marks in parts)


def union_members(type_: Any) -> tuple[Any, ...]:
    return get_args(type_) if get_origin(type_) in (Union, types.UnionType) else ()


def alternatives(type_: Any) -> list[tuple[Any, list[Any]]]:
    """The type, or every member if it is a union, each with its marks."""
    type_, marks = unwrap(type_)
    if isinstance(type_, TypeAliasType):
        return alternatives(type_.__value__)
    members = union_members(type_)
    return [item for member in members for item in alternatives(member)] if members else [(type_, marks)]


def discriminator(marks: list[Any]) -> str | None:
    return next((mark.key for mark in marks if isinstance(mark, OneOf)), None)


@functools.cache
def tagged(members: tuple[Any, ...], key: str) -> dict[Any, Any]:
    """The member of a union for each value of its `key` field."""
    return {tag: type_ for type_ in members for spec in specs(type_) if spec.key == key for tag in get_args(spec.type)}
