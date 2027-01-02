"""
Converts calls from clients of older API versions.

`api/versions` has the schema of every released version and `api/changes` has the conversions that a schema cannot
express. The current version has no file, its schema is made from the models.
"""

from collections.abc import Callable
import copy
import errno
import functools
import importlib
import itertools
import json
import pathlib
from typing import Any

from middlewared.api import CURRENT_VERSION
from middlewared.api.aliases import aliases
from middlewared.api.base.model import BaseModel
from middlewared.api.base.server.doc import inline_event_refs, inline_method_refs
from middlewared.api.base.types.string import SECRET_VALUE
from middlewared.service_exception import ValidationErrors
from middlewared.utils.pydantic_ import model_json_schema

type Schema = dict[str, Any]
type Converters = dict[str, Callable[[dict[str, Any]], dict[str, Any]]]

API_DIR = pathlib.Path(__file__).parents[2]
REF = "#/$defs/"


def reachable(schema: Schema, defs: dict[str, Schema]) -> dict[str, Schema]:
    """The types that `schema` uses, directly or through other types."""
    found: dict[str, Schema] = {}
    nodes: list[Any] = [schema]
    while nodes:
        node = nodes.pop()
        if isinstance(node, list):
            nodes.extend(node)
        elif isinstance(node, dict):
            nodes.extend(node.values())
            if isinstance(ref := node.get("$ref"), str) and (name := ref.removeprefix(REF)) not in found:
                found[name] = defs[name]
                nodes.append(defs[name])
    return found


def shape(value: Any) -> str:
    match value:
        case None:
            return "null"
        case bool():
            return "boolean"
        case int():
            return "integer"
        case float():
            return "number"
        case dict():
            return "object"
        case list() | tuple() | set():
            return "array"
    return "string"  # also dates and addresses, which are strings for the client


class Types:
    """The types of one API version."""

    def __init__(self, defs: dict[str, Schema]):
        self.defs = defs
        self._options: dict[int, list[Schema]] = {}
        self._children: dict[tuple[int, str], Schema | None] = {}
        self._unchanged: dict[tuple[int, int], bool] = {}

    def options(self, schema: Schema) -> list[Schema]:
        """The alternatives of `schema`, with references resolved."""
        if (result := self._options.get(id(schema))) is None:
            if ref := schema.get("$ref"):
                result = self.options(self.defs[ref.removeprefix(REF)])
            elif members := schema.get("anyOf") or schema.get("oneOf") or schema.get("allOf"):
                result = [option for member in members for option in self.options(member)]
            else:
                result = [schema]
            self._options[id(schema)] = result
        return result

    def child(self, schema: Schema, key: str) -> Schema | None:
        """Schema of the list items (`items`) or dict values (`additionalProperties`)."""
        if (id(schema), key) not in self._children:
            found = [option[key] for option in self.options(schema) if isinstance(option.get(key), dict)]
            self._children[id(schema), key] = {"anyOf": found} if found else None
        return self._children[id(schema), key]

    def models(self, schema: Schema) -> list[Schema]:
        return [option for option in self.options(schema) if "properties" in option]

    def model(self, schema: Schema, value: dict[str, Any], parent: dict[str, Any]) -> Schema | None:
        models = self.models(schema)
        if len(models) == 1:
            return models[0]
        return next((model for model in models if self.fits_model(model, value, parent)), None)

    def fits_model(self, model: Schema, value: dict[str, Any], parent: dict[str, Any]) -> bool:
        props, tags = model["properties"], model.get("x-tag", {})
        return (
            all(value.get(key, parent.get(key, tag)) == tag for key, tag in tags.items())
            and all(key in value or key in tags for key in model.get("required", ()))
            and (bool(model.get("additionalProperties")) or value.keys() <= props.keys() | tags.keys())
            and all(self.fits(props[key], item) for key, item in value.items() if key in props)
        )

    def fits(self, schema: Schema, value: Any) -> bool:
        """Whether `value` has the right shape. Everything else is up to the current model."""
        return value == SECRET_VALUE or any(self._fits(option, value) for option in self.options(schema))

    def _fits(self, option: Schema, value: Any) -> bool:
        if "const" in option:
            return bool(value == option["const"])
        if "enum" in option:
            return value in option["enum"]
        actual = shape(value)
        expected = option.get("type", actual)
        if expected != actual and (expected, actual) != ("number", "integer"):
            return False
        if actual == "array":
            return all(self.fits(option.get("items") or {}, item) for item in value)
        if actual == "object" and "properties" in option:
            return self.fits_model(option, value, {})
        if actual == "object":
            return all(self.fits(option.get("additionalProperties") or {}, item) for item in value.values())
        return True

    def unchanged(self, schema: Schema, other: "Types", other_schema: Schema, converters: Converters) -> bool:
        """Whether `schema` means the same in the `other` version, so that values do not need a closer look."""
        if self is other:
            return False  # only defaults are filled in
        key = id(schema), id(other_schema)
        if (result := self._unchanged.get(key)) is None:
            used = reachable(schema, self.defs)
            result = (
                schema == other_schema
                and used == reachable(other_schema, other.defs)
                and not any(converter_name(t) in converters for t in (schema, *used.values()))
            )
            self._unchanged[key] = result
        return result


def converter_name(schema: Schema) -> str:
    # A row of a query that used `select` has its own type.
    return str(schema.get("title")).replace("QueryResultItem", "Entry")


class Step:
    """Converts values from the types of one version to those of the next or the previous one."""

    def __init__(self, src: Types, dst: Types, upgrade: bool, converters: Converters = {}):
        self.src = src
        self.dst = dst
        self.upgrade = upgrade
        self.converters = converters

    def convert(self, value: Any, old: Schema, new: Schema, parent: dict[str, Any] = {}) -> Any:
        if isinstance(value, list):
            a, b = self.src.child(old, "items"), self.dst.child(new, "items")
            return [self.convert(item, a, b) for item in value] if a and b else value

        if not isinstance(value, dict) or self.src.unchanged(old, self.dst, new, self.converters):
            return value

        if model := self.src.model(old, value, parent):
            targets = self.dst.models(new)
            for target in targets:
                if len(targets) == 1 or target["title"] == model["title"]:
                    return self.convert_model(value, model, target)
        elif (a := self.src.child(old, "additionalProperties")) and (b := self.dst.child(new, "additionalProperties")):
            return {key: self.convert(item, a, b) for key, item in value.items()}

        return value

    def convert_model(
        self, value: dict[str, Any], old: Schema, new: Schema, renames: dict[str, str] = {}
    ) -> dict[str, Any]:
        before, after = old["properties"], new["properties"]
        result = {}
        for key, item in value.items():
            name = renames.get(key, key)
            known = key in before and name in after
            result[name] = self.convert(item, before[key], after[name], value) if known else item
        for key, prop in after.items():
            # A field that both versions have is only missing when it was not selected, or not sent in an update.
            if key not in result and "default" in prop and (key not in before or self.src is self.dst):
                result[key] = copy.deepcopy(prop["default"])
        if converter := self.converters.get(converter_name(new if self.upgrade else old)):
            result = converter(result)
        if new.get("additionalProperties"):
            return result
        return {key: item for key, item in result.items() if key in after or key not in before}


@functools.cache
def changes(version: str) -> tuple[Converters, Converters]:
    """`upgrade` and `downgrade` between `version` and the one before it."""
    name = version.replace(".", "_")
    if not (API_DIR / f"changes/{name}.py").exists():
        return {}, {}
    module = importlib.import_module(f"middlewared.api.changes.{name}")
    return getattr(module, "upgrade", {}), getattr(module, "downgrade", {})


@functools.cache
def frozen_versions() -> list[str]:
    """Every older version, oldest first. A release branch also has the file of its own version."""
    names = {path.stem.replace("_", ".") for path in (API_DIR / "versions").glob("v*.json")}
    return sorted(names - {CURRENT_VERSION}, key=lambda name: [int(part) for part in name[1:].split(".")])


def read_frozen(version: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((API_DIR / f"versions/{version.replace('.', '_')}.json").read_text())
    types: dict[str, dict[str, Schema]] = {"accepts": {}, "returns": {}, "events": {}}
    for side, name, schema in data["types"]:
        types[side][name] = schema
    return {**data, "types": types}


def thaw(version: str, keep_refs: bool) -> dict[str, Any]:
    """The dump that `freeze` was called with."""
    data = read_frozen(aliases.get(version, version))
    for section, inline in (("methods", inline_method_refs), ("events", inline_event_refs)):
        for item in data[section]:
            for key, schema in item["schemas"].items():
                if defs := reachable(schema, data["types"][key if key in ("accepts", "returns") else "events"]):
                    schema["$defs"] = defs
            if not keep_refs:
                # `replace_refs` changes its input, and these schemas share their types.
                item["schemas"] = inline({key: copy.deepcopy(schema) for key, schema in item["schemas"].items()})
    return {"version": version, "version_title": version, "methods": data["methods"], "events": data["events"]}


@functools.cache
def load(version: str) -> dict[str, Any]:
    data = read_frozen(version)
    return {
        "methods": {method["name"]: method["schemas"] for method in data["methods"]},
        "accepts": Types(data["types"]["accepts"]),
        "returns": Types(data["types"]["returns"]),
    }


@functools.cache
def current(model: type[BaseModel], mode: str) -> tuple[Types, Schema]:
    schema = model_json_schema(model, mode=mode)
    return Types(schema.pop("$defs", {})), schema


def has_method(version: str, method: str) -> bool:
    return method in load(aliases.get(version, version))["methods"]


def steps(version: str, method: str, side: str) -> list[tuple[Types, Schema, str]]:
    """The schema of `method` in `version` and in each later one, without the current version."""
    versions = frozen_versions()
    versions = versions[versions.index(aliases.get(version, version)) :]
    return [(load(v)[side], load(v)["methods"][method][side], v) for v in versions if has_method(v, method)]


def upgrade_params(version: str, method: str, params: list[Any], model: type[BaseModel]) -> list[Any]:
    """Convert the `params` of a client of `version` to those of the current `model`."""
    chain = [*steps(version, method, "accepts"), (*current(model, "validation"), CURRENT_VERSION)]
    types, schema, _ = chain[0]
    names = list(schema["properties"])
    if len(params) > len(names):
        verrors = ValidationErrors()
        verrors.add("", f"Too many arguments (expected {len(names)}, found {len(params)})", errno.EINVAL)
        raise verrors

    value = Step(types, types, True).convert_model(dict(zip(names, params)), schema, schema)
    for (src, old, _), (dst, new, later) in itertools.pairwise(chain):
        converters = changes(later)[0]
        renames = {}
        if converter_name(new) not in converters:
            # Parameters are sent by position, so a new name is not a change for the client.
            pairs = zip(old["properties"], new["properties"])
            renames = {a: b for a, b in pairs if a not in new["properties"] and b not in old["properties"]}
        value = Step(src, dst, True, converters).convert_model(value, old, new, renames)

    # Stop at the first argument that is missing, so that the current model reports it.
    fields = [field.alias or name for name, field in model.model_fields.items()]
    return [value[field] for field in itertools.takewhile(value.__contains__, fields)]


def downgrade_result(version: str, method: str, result: Any, model: type[BaseModel]) -> Any:
    """Convert the `result` of the current `model` to that of a client of `version`."""
    chain = [*steps(version, method, "returns"), (*current(model, "serialization"), CURRENT_VERSION)]
    value = {"result": result}
    for (src, old, later), (dst, new, _) in itertools.pairwise(reversed(chain)):
        value = Step(src, dst, False, changes(later)[1]).convert(value, old, new)
    return value["result"]
