import copy
import inspect
import json
import re
from typing import Any

from pydantic import BaseModel

from middlewared.api.aliases import aliases
from middlewared.api.base.handler.frozen import reachable, read_frozen
from middlewared.role import RoleManager
from middlewared.utils.pydantic_ import model_json_schema

from ..jsonschema import replace_refs
from .api import API
from .event import Event
from .method import Method

_LIST_MARKER_RE = re.compile(r"([-*+]|[0-9]+\.|#\.) ")
_METHOD_REF_RE = re.compile(r":method:`([\w.]+)`")


def expand_method_refs(doc: str) -> str:
    """Expand ``:method:`x``` shorthand into a full ``:doc:`` cross-reference."""
    return _METHOD_REF_RE.sub(r":doc:`\1 <api_methods_\1>`", doc)


def _is_unindented_prose(block: list[str]) -> bool:
    """Whether a blank-line-delimited block is a plain prose paragraph to unwrap."""
    # Any indentation means the block is a literal block, block quote, table, or a
    # list/definition item with continuation lines: its line structure matters.
    if any(line[:1].isspace() for line in block):
        return False
    # Directives and list items rely on their line structure too.
    first = block[0]
    if first.startswith(".. ") or _LIST_MARKER_RE.match(first):
        return False
    return True


def reflow_docstring(doc: str) -> str:
    """Unwrap hard-wrapped prose paragraphs while leaving RST structure intact.

    Method docstrings are hard-wrapped for readability in source. A
    blank-line-delimited block of entirely unindented prose is joined into a single
    line so it reflows when rendered as HTML. Any block that carries indentation (a
    literal block, block quote, table, or a list/definition item with continuation
    lines) or that opens with a directive or list marker is left exactly as written,
    so its structure is preserved rather than mangled.

    ``:method:`x``` shorthand references are expanded into full ``:doc:`` cross-references.
    """
    doc = expand_method_refs(doc)
    out: list[str] = []
    block: list[str] = []

    def flush() -> None:
        if not block:
            return
        if _is_unindented_prose(block):
            out.append(" ".join(line.strip() for line in block))
        else:
            out.extend(block)
        block.clear()

    for line in doc.split("\n"):
        if line.strip():
            block.append(line)
        else:
            flush()
            out.append("")

    flush()

    return "\n".join(out).strip()


class APIDump(BaseModel):
    version: str
    version_title: str
    methods: list["APIDumpMethod"]
    events: list["APIDumpEvent"]


class APIDumpMethod(BaseModel):
    name: str
    roles: list[str]
    doc: str | None
    schemas: dict[str, Any]
    removed_in: str | None
    job: bool = False
    input_pipes: bool = False
    output_pipes: bool = False
    check_pipes: bool = True


class APIDumpEvent(BaseModel):
    name: str
    roles: list[str]
    doc: str | None
    schemas: dict[str, Any]
    removed_in: str | None


def inline_method_refs(schemas: dict[str, Any]) -> dict[str, Any]:
    accepts = replace_refs(schemas["accepts"])
    returns = replace_refs(schemas["returns"])
    return {
        "type": "object",
        "properties": {
            "Call parameters": {
                "type": "array",
                "prefixItems": [{**prop, "title": name} for name, prop in accepts.get("properties", {}).items()],
                "items": False,
            },
            "Return value": returns["properties"]["result"],
        },
    }


def inline_event_refs(schemas: dict[str, Any]) -> dict[str, Any]:
    return {"type": "object", "properties": {name: replace_refs(schema) for name, schema in schemas.items()}}


def freeze(dump: APIDump) -> str:
    """Contents of an `api/versions` file: `dump`, with the types that methods share moved to one list.

    There is one method, event or type on each line, so that a diff shows what changed.
    """
    data = dump.model_dump()
    types: dict[tuple[str, str], Any] = {}
    for item in data["methods"] + data["events"]:
        for key, schema in item["schemas"].items():
            side = key if key in ("accepts", "returns") else "events"
            for name, type_ in schema.pop("$defs", {}).items():
                if types.setdefault((side, name), type_) != type_:
                    raise ValueError(f"{item['name']}: there are two different types called {name}")

    sections = {
        "methods": data["methods"],
        "events": data["events"],
        "types": [[*key, type_] for key, type_ in types.items()],
    }
    lines = (f'"{name}": [\n' + ",\n".join(map(json.dumps, items)) + "\n]" for name, items in sections.items())
    return "{\n" + ",\n".join(lines) + "\n}\n"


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


class APIDumper:
    """Dumps an API version's methods and events as JSON schemas.

    By default, schemas are post-processed for the documentation builder: every `$ref` is
    replaced with an inline copy of its definition and the `$defs` tables are dropped. With
    `keep_refs=True`, each method/event schema is instead emitted as pydantic's native
    output — a standalone JSON Schema document that retains the `$defs` table, named model
    definitions, and resolvable discriminator mappings — for consumers that need model
    identities (e.g. client code generators).
    """

    def __init__(
        self, version: str, version_title: str, api: API, role_manager: RoleManager, *, keep_refs: bool = False
    ):
        self.version = version
        self.version_title = version_title
        self.api = api
        self.role_manager = role_manager
        self.keep_refs = keep_refs

    async def dump(self) -> APIDump:
        return APIDump(
            version=self.version,
            version_title=self.version_title,
            methods=await self._dump_methods(),
            events=self._dump_events(),
        )

    async def _dump_methods(self) -> list[APIDumpMethod]:
        result = []
        for method in self.api.methods:
            if method.serviceobj._config.private:
                continue

            if getattr(method.methodobj, "_private", False):
                continue

            if not hasattr(method.methodobj, "new_style_accepts"):
                continue

            method_dump = await self._dump_method(method)
            if method_dump is None:
                continue

            result.append(method_dump)

        return sorted(result, key=lambda method: method.name)

    async def _dump_method(self, method: Method) -> "APIDumpMethod | None":
        schemas = await self._dump_method_schemas(method)
        if schemas is None:
            return None

        name = method.name
        plugin, method_name = name.rsplit(".", 1)
        if method_name in ("do_create", "do_update", "do_delete"):
            method_name = method_name[3:]
        name = f"{plugin}.{method_name}"

        methodobj_ = method.methodobj
        if doc := inspect.getdoc(methodobj_):
            doc = reflow_docstring(doc)

        input_pipes, output_pipes, check_pipes = False, False, True
        if job := getattr(methodobj_, "_job", None):
            pipes = job["pipes"]
            input_pipes = "input" in pipes
            output_pipes = "output" in pipes
            check_pipes = job["check_pipes"]

            # FIXME: If we decide to keep the jobs, make this nicer (a badge?)
            if doc:
                doc = doc + "\r\n\r\n"
            else:
                doc = ""

            doc += "This method is a job."

        return APIDumpMethod(
            name=name,
            roles=sorted(self.role_manager.atomic_roles_for_method(name)),
            doc=doc,
            schemas=schemas,
            removed_in=method.removed_in,
            job=bool(job),
            input_pipes=input_pipes,
            output_pipes=output_pipes,
            check_pipes=check_pipes,
        )

    async def _dump_method_schemas(self, method: Method) -> dict[str, Any] | None:
        accepts_model = await method.accepts_model()
        returns_model = await method.returns_model()
        if accepts_model is None or returns_model is None:
            return None

        accepts_json_schema = model_json_schema(accepts_model)
        returns_json_schema = model_json_schema(returns_model, mode="serialization")

        schemas = {"accepts": accepts_json_schema, "returns": returns_json_schema}
        return schemas if self.keep_refs else inline_method_refs(schemas)

    def _dump_events(self) -> list[APIDumpEvent]:
        result = []
        for event in self.api.events:
            if event.event["private"]:
                continue

            if not event.event["models"]:
                continue

            result.append(self._dump_event(event))

        return sorted(result, key=lambda event: event.name)

    def _dump_event(self, event: Event) -> APIDumpEvent:
        return APIDumpEvent(
            name=event.name,
            roles=sorted(self.role_manager.atomic_roles_for_event(event.name)),
            doc=event.event["description"],
            schemas=self._dump_event_schemas(event),
            removed_in=event.event["removed_in"],
        )

    def _dump_event_schemas(self, event: Event) -> dict[str, Any]:
        schemas = {name: model_json_schema(model) for name, model in event.event["models"].items()}
        return schemas if self.keep_refs else inline_event_refs(schemas)
