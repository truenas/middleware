from typing import Any, Literal, get_args, get_origin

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


def model_json_schema(model: type[BaseModel], *args: Any, **kwargs: Any) -> dict[str, Any]:
    kwargs.setdefault("schema_generator", _GenerateJsonSchema)
    return model.model_json_schema(*args, **kwargs)
