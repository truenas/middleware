import pytest

from middlewared.api.base import (
    Field,
    NotRequired,
    Secret,
    dump,
    model,
    query_result,
    validate,
)
from middlewared.api.base.handler.accept import accept_params
from middlewared.service_exception import ValidationErrors


def check_serialization(test_model: type, test_cases: list[tuple[dict, dict]] | list[dict]):
    """
    Args:
        test_model: The model to serialize.
        test_cases: The first dictionary of each test case is the arguments to pass to the model; the second dictionary
            is the expected result of serialization. A test case represented by a single dictionary will expect the
            result of serialization to equal the args.
    """
    for test_case in test_cases:
        args, expected = (test_case, test_case) if isinstance(test_case, dict) else test_case
        result = dump(validate(test_model, args), secrets=True)
        assert result == expected, (args, expected, result)


def test_excluded_field():
    @model
    class Object:
        id: int
        name: str

    @model(omit=("id",))
    class CreateObject(Object):
        pass

    @model
    class CreateArgs:
        data: CreateObject

    with pytest.raises(ValidationErrors) as ve:
        accept_params(CreateArgs, [{"id": 1, "name": "Ivan"}])

    assert ve.value.errors[0].attribute == "data.id"
    assert ve.value.errors[0].errmsg == "Extra inputs are not permitted"


def test_not_required():
    @model
    class NestedModel:
        a: int = NotRequired

    @model
    class ParentModel:
        k: int

    @model(omit=("k",))
    class NotRequiredTestModel(ParentModel):
        b: int
        c: int = 3
        d: int = NotRequired
        e: NestedModel
        f: NestedModel = Field(default_factory=NestedModel)
        # default_factory must be used here
        g: NestedModel = NotRequired
        h: list[NestedModel] = NotRequired
        i_: int = Field(api_name="i", default=NotRequired)
        j: Secret[int] = NotRequired

    test_cases = (
        (
            {"b": 2, "e": {}},
            {"b": 2, "c": 3, "e": {}, "f": {}}
        ),
        (
            {"b": 2, "e": {"a": 1}},
            {"b": 2, "c": 3, "e": {"a": 1}, "f": {}}
        ),
        (
            {"b": 2, "c": -3, "e": {}},
            {"b": 2, "c": -3, "e": {}, "f": {}}
        ),
        (
            {"b": 2, "d": 4, "e": {}},
            {"b": 2, "c": 3, "d": 4, "e": {}, "f": {}}
        ),
        (
            {"b": 2, "e": {}, "f": {}},
            {"b": 2, "c": 3, "e": {}, "f": {}}
        ),
        (
            {"b": 2, "e": {}, "f": {"a": 1}},
            {"b": 2, "c": 3, "e": {}, "f": {"a": 1}}
        ),
        (
            {"b": 2, "e": {}, "g": {}},
            {"b": 2, "c": 3, "e": {}, "f": {}, "g": {}}
        ),
        (
            {"b": 2, "e": {}, "g": {"a": 1}},
            {"b": 2, "c": 3, "e": {}, "f": {}, "g": {"a": 1}}
        ),
        (
            {"b": 2, "e": {}, "h": []},
            {"b": 2, "c": 3, "e": {}, "f": {}, "h": []}
        ),
        (
            {"b": 2, "e": {}, "h": [{}]},
            {"b": 2, "c": 3, "e": {}, "f": {}, "h": [{}]}
        ),
        (
            {"b": 2, "e": {}, "h": [{"a": 1}]},
            {"b": 2, "c": 3, "e": {}, "f": {}, "h": [{"a": 1}]}
        ),
        (
            {"b": 2, "e": {}, "h": [{"a": 1}, {}]},
            {"b": 2, "c": 3, "e": {}, "f": {}, "h": [{"a": 1}, {}]}
        ),
        (
            {"b": 2, "e": {}, "i": 4},
            {"b": 2, "c": 3, "e": {}, "f": {}, "i": 4}
        ),
        (
            {"b": 2, "e": {}, "j": 4},
            {"b": 2, "c": 3, "e": {}, "f": {}, "j": 4}
        ),
    )
    check_serialization(NotRequiredTestModel, test_cases)


def test_update():
    @model
    class NestedModel:
        a: int

    @model(update=True)
    class NestedUpdateModel:
        y: str

    @model(update=True)
    class UpdateModel:
        b: int
        c: NestedModel
        d: NestedUpdateModel

    test_cases = (
        {},
        {"b": 2},
        {"c": {"a": 1}},
        {"d": {}},
        {"d": {"y": ""}},
    )
    check_serialization(UpdateModel, test_cases)


def test_not_required_entry_field():
    @model
    class MyEntry:
        x: int = NotRequired

    MyQueryResult = query_result(MyEntry)
    check_serialization(MyQueryResult, [
        {"result": []},
        {"result": {}},
        {"result": {"x": 4}},
    ])


