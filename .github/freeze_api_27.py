"""
Write the `api/versions` file of a 27 branch, which has no `--freeze-api` and still uses pydantic.

`PYTHONPATH` must be a checkout of that branch, with `api/base/server/doc.py` from master.
"""

import asyncio
import os
import sys
from typing import Any, Literal, get_args, get_origin

from middlewared.api.base import jsonschema
from pydantic import BaseModel, Secret, ValidationError
from pydantic.json_schema import GenerateJsonSchema
from pydantic_core import PydanticSerializationError, to_jsonable_python


class _GenerateJsonSchema(GenerateJsonSchema):
    def model_schema(self, schema: Any) -> Any:
        result = super().model_schema(schema)
        for name, field in schema["cls"].model_fields.items():
            if field.exclude and get_origin(field.annotation) is Literal:
                # Selects this model in a union, but only the object around it has the value.
                result.setdefault("x-tag", {})[name] = to_jsonable_python(get_args(field.annotation)[0])

            prop = result.get("properties", {}).get(field.alias or name)
            if prop is None or field.is_required():
                continue

            # Pydantic leaves out defaults that are made by a factory, and redacts secrets in the others. A default is
            # a constant in the code and not a secret of the user.
            prop.pop("default", None)
            try:
                default = field.get_default(call_default_factory=True)
                if isinstance(default, Secret):
                    default = default.get_secret_value()
                if isinstance(default, BaseModel):
                    default = BaseModel.model_dump(default, by_alias=True, context={"expose_secrets": True})
                prop["default"] = to_jsonable_python(default)
            except (PydanticSerializationError, ValidationError):
                pass  # `undefined`, or a model that rejects its own default

        return result


def json_schema(model: type[BaseModel], *, output: bool = False) -> dict[str, Any]:
    return model.model_json_schema(
        mode="serialization" if output else "validation", schema_generator=_GenerateJsonSchema
    )


jsonschema.json_schema = json_schema

from middlewared.api.base.server.doc import APIDumper, freeze  # noqa: E402
from middlewared.api.base.server.method import Method  # noqa: E402
from middlewared.main import Middleware  # noqa: E402


async def main() -> None:
    middleware = Middleware(print_version=False)
    middleware._Middleware__plugins_load()
    api = middleware._load_apis()["current"]
    Method.removed_in = property(lambda method: getattr(method.methodobj, "_removed_in", None))
    for event in api.events:
        event.event.setdefault("removed_in", None)

    dumper = APIDumper(api.version, api.version, api, middleware.role_manager, keep_refs=True)
    sys.stdout.write(freeze(await dumper.dump()))


asyncio.run(main())
sys.stdout.flush()
os._exit(0)
