"""Fill in the questions of an app by name, and read the answers by name."""

from typing import Any

from middlewared.api.base import dump as dump_model
from middlewared.api.base import is_model, validate
from middlewared.api.base.fields import specs
from middlewared.plugins.apps import schema_construction_utils


class Answers:
    def __init__(self, model: Any):
        self._model = model

    def __getattr__(self, name: str) -> Any:
        for spec in specs(type(self._model)):
            if spec.key == name:
                return answers(getattr(self._model, spec.name))
        raise AttributeError(name)


def answers(value: Any) -> Any:
    if isinstance(value, list):
        return [answers(item) for item in value]
    return Answers(value) if is_model(value) else value


def generate_model(*args: Any, **kwargs: Any) -> Any:
    model = schema_construction_utils.generate_model(*args, **kwargs)
    return lambda **values: Answers(validate(model, values))


def dump(value: Answers) -> dict[str, Any]:
    return dump_model(value._model)
