"""Describes models as JSON schemas."""

from collections.abc import Iterable
import contextlib
from datetime import date, datetime
import enum
import inspect
from typing import Any, Literal, TypeAliasType, get_args, get_origin

from middlewared.service_exception import ValidationErrors

from .fields import (
    FULL_ADMIN_RULE,
    JsonSchemaExtra,
    Limits,
    Mark,
    Spec,
    discriminator,
    is_model,
    specs,
    tagged,
    union_members,
    unwrap,
)
from .models import dump

__all__ = ["add_attrs", "get_json_schema", "json_schema", "replace_refs"]

LIMITS = {"ge": "minimum", "gt": "exclusiveMinimum", "le": "maximum", "lt": "exclusiveMaximum", "pattern": "pattern"}
LENGTHS = {str: ("minLength", "maxLength"), list: ("minItems", "maxItems"), set: ("minItems", "maxItems")}
TYPES: dict[Any, dict[str, Any]] = {
    str: {"type": "string"},
    int: {"type": "integer"},
    float: {"type": "number"},
    bool: {"type": "boolean"},
    dict: {"type": "object"},
    list: {"type": "array", "items": {}},
    set: {"type": "array", "items": {}, "uniqueItems": True},
    tuple: {"type": "array", "items": {}},
    type(None): {"type": "null"},
    datetime: {"type": "string", "format": "date-time"},
    date: {"type": "string", "format": "date"},
}


def json_schema(model: Any, *, output: bool = False) -> dict[str, Any]:
    """:param output: describe what `dump` makes, and not what `validate` accepts"""
    defs: dict[str, Any] = {}
    result = model_schema(model, defs, output)
    return {"$defs": defs, **result} if defs else result


def is_public(spec: Spec) -> bool:
    return Mark.PRIVATE not in spec.marks and not spec.metadata["hidden"]


def model_schema(model: Any, defs: dict[str, Any], output: bool) -> dict[str, Any]:
    fields = [spec for spec in specs(model) if is_public(spec)]
    shown = [spec for spec in fields if not (output and spec.metadata["exclude"])]
    result: dict[str, Any] = {
        "type": "object",
        "title": model.__name__,
        "properties": {spec.key: field_schema(spec, defs, output) for spec in shown},
    }
    if model._unknown != "ignore":
        result["additionalProperties"] = model._unknown == "keep"
    if required := [spec.key for spec in shown if spec.default is None]:
        result["required"] = required
    if (doc := model.__dict__["__doc__"]) and not doc.startswith(f"{model.__name__}("):  # made by `dataclass`
        result["description"] = inspect.cleandoc(doc)
    # These fields select the model in a union, but only the object around it has the value.
    if tags := {spec.key: get_args(spec.type)[0] for spec in fields if spec.metadata["exclude"]}:
        result["x-tag"] = tags
    return result


def field_schema(spec: Spec, defs: dict[str, Any], output: bool) -> dict[str, Any]:
    result = type_schema(spec.type, spec.marks, defs, output)
    # A model has its own title
    options = [option for option in result.get("anyOf", [result]) if option != TYPES[type(None)]]
    if len(options) != 1 or "$ref" not in options[0]:
        result["title"] = spec.key.replace("_", " ").title().strip()
    description = spec.metadata["description"]
    if Mark.FULL_ADMIN in spec.marks:
        description = f"{description}\n\n{FULL_ADMIN_RULE}".strip()
    if description:
        result["description"] = description
    if spec.metadata["examples"]:
        result["examples"] = spec.metadata["examples"]
    with contextlib.suppress(ValidationErrors):  # a model that needs more than its defaults
        if spec.default and is_json(default := dump(spec.default(), secrets=True)):
            result["default"] = default
    return result


def is_json(value: Any) -> bool:
    if isinstance(value, dict):
        return all(map(is_json, value.values()))
    return all(map(is_json, value)) if isinstance(value, list) else isinstance(value, (str, int, float, type(None)))


def type_schema(type_: Any, marks: list[Any], defs: dict[str, Any], output: bool) -> dict[str, Any]:
    type_, inner = unwrap(type_)
    marks = inner + marks
    origin, args = get_origin(type_) or type_, get_args(type_)
    result: dict[str, Any]

    if is_model(type_) or isinstance(type_, TypeAliasType):
        name = type_.__name__
        if name not in defs:
            defs[name] = {}
            if is_model(type_):
                defs[name] = model_schema(type_, defs, output)
            else:
                defs[name] = {**type_schema(type_.__value__, [], defs, output), "title": name}
        result = {"$ref": f"#/$defs/{name}"}
    elif members := union_members(type_):
        rest = [member for member in members if member is not type(None)]
        limits = [mark for mark in marks if isinstance(mark, Limits)] if len(rest) == 1 else []
        marks = [mark for mark in marks if not isinstance(mark, Limits)]
        options = []
        for member in rest:
            if (option := type_schema(member, limits, defs, output)) not in options:
                options.append(option)
        if key := discriminator(marks):
            mapping = {str(tag): f"#/$defs/{member.__name__}" for tag, member in tagged(tuple(rest), key).items()}
            options = [{"oneOf": options, "discriminator": {"propertyName": key, "mapping": mapping}}]
        options += [TYPES[type(None)]] * (len(rest) < len(members))
        result = options[0] if len(options) == 1 else {"anyOf": options}
    elif origin is Literal:
        result = choices(args)
    elif isinstance(type_, enum.EnumType):
        result = choices(type_.__members__.values())
    elif origin is tuple and args:
        items = [type_schema(arg, [], defs, output) for arg in args]
        result = {"type": "array", "prefixItems": items, "minItems": len(items), "maxItems": len(items)}
    elif origin is dict and args:
        values = type_schema(args[1], [], defs, output)
        result = {"type": "object"} | ({"additionalProperties": values} if values else {})
    elif origin in (list, set) and args:
        result = {**TYPES[origin], "items": type_schema(args[0], [], defs, output)}
    else:
        result = dict(TYPES.get(type_, {}))

    for mark in marks:
        if isinstance(mark, Limits):
            result |= {name: value for key, name in LIMITS.items() if (value := getattr(mark, key)) is not None}
            for name, value in zip(LENGTHS.get(origin, ()), (mark.min_length, mark.max_length)):
                if value is not None:
                    result[name] = value
        elif isinstance(mark, JsonSchemaExtra):
            result |= mark.extra
    return result


def choices(values: Iterable[Any]) -> dict[str, Any]:
    values = [value.value if isinstance(value, enum.Enum) else value for value in values]
    result: dict[str, Any] = {"const": values[0]} if len(values) == 1 else {"enum": values}
    kinds = {type(value) for value in values}
    return result | TYPES[kinds.pop()] if len(kinds) == 1 else result


def get_json_schema(model: Any) -> list[dict[str, Any]]:
    schema = add_attrs(replace_refs(json_schema(model)))
    return [schema["properties"][spec.key] for spec in specs(model) if is_public(spec)]


def replace_refs[T](data: T, defs: dict[str, Any] | None = None) -> T:
    """Recursively replace all refs in the given schema with their respective definitions.

    :param data: JSON schema. Contents are not preserved.
    :return: The new JSON schema with refs replaced by their definitions.
    """
    if isinstance(data, dict):
        defs = data.pop("$defs", defs)
        if "$ref" in data:
            ref = data.pop("$ref")
            data = {**defs[ref.removeprefix("#/$defs/")], **data}  # type: ignore[assignment,index]

        return {k: replace_refs(v, defs) for k, v in data.items()}  # type: ignore[return-value]
    elif isinstance(data, list):
        return [replace_refs(v, defs) for v in data]  # type: ignore[return-value]
    else:
        return data


def add_attrs[T](schema: T) -> T:
    # FIXME: This is only here for backwards compatibility and should be removed eventually
    if isinstance(schema, dict):
        if schema.get("type") == "object" and isinstance(schema.get("properties"), dict):
            schema = {  # type: ignore[assignment]
                **schema,
                "_attrs_order_": list(schema["properties"].keys()),
                "properties": {
                    k: {
                        **v,
                        "title": k,
                        "_name_": k,
                        "_required_": k in schema.get("required", [])
                    }
                    for k, v in schema["properties"].items()
                },
            }

        if schema.get("type") == "array" and "items" in schema and not isinstance(schema["items"], list):
            schema["items"] = [schema["items"]]  # FIXME: Non-standard compliant

        return {k: add_attrs(v) for k, v in schema.items()}  # type: ignore[return-value]
    elif isinstance(schema, list):
        return [add_attrs(s) for s in schema]  # type: ignore[return-value]
    else:
        return schema
