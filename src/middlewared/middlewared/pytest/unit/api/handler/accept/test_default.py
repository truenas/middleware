
from middlewared.api.base import Field, model
from middlewared.api.base.handler.accept import accept_params


def test_default_dict():
    @model
    class Options:
        force: bool = False

    @model
    class MethodArgs:
        id: int
        options: Options = Field(default=Options())

    assert accept_params(MethodArgs, [1, {"force": True}]) == [1, {"force": True}]
    assert accept_params(MethodArgs, [1]) == [1, {"force": False}]
