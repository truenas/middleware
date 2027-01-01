from middlewared.api.base import model, single_argument_result
from middlewared.api.base.handler.result import serialize_result


def test_preserves_types():
    @single_argument_result
    @model
    class MethodResult:
        data: dict

    value = {
        "data": {
            "id": {1, 2, 3},
        },
    }

    assert serialize_result(MethodResult, value, False, False) == value
