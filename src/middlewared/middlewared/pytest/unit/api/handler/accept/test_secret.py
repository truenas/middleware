
from middlewared.api.base import Secret, model
from middlewared.api.base.handler.accept import accept_params


def test_private_str():
    @model
    class MethodArgs:
        password: Secret[str]

    assert accept_params(MethodArgs, ["pass"]) == ["pass"]
