from typing import Annotated

import pytest

from middlewared.api.base import (
    Field,
    Limits,
    NotRequired,
    Private,
    dump,
    model,
    validate,
)
from middlewared.api.base.handler.accept import accept_params
from middlewared.api.base.jsonschema import json_schema
from middlewared.api.base.models import make_model
from middlewared.api.v28_0_0.common import QueryArgs
from middlewared.service_exception import ValidationErrors

ERRMSG = "Extra inputs are not permitted"


@model
class Internal:
    name: str
    bypass: Private[bool] = False


@model
class InternalArgs:
    data: Internal


def model_args(type_: type) -> type:
    """Wrap a model into an args model that accepts it as a single parameter."""
    return make_model("Args", __name__, {"data": type_})


def test_private_field_is_rejected():
    """A `Private` field must be as unspecifiable as a field that does not exist at all."""
    with pytest.raises(ValidationErrors) as ve:
        accept_params(InternalArgs, [{"name": "ivan", "bypass": True}])

    assert ve.value.errors[0].attribute == "data.bypass"
    assert ve.value.errors[0].errmsg == ERRMSG

    with pytest.raises(ValidationErrors) as nonexistent:
        accept_params(InternalArgs, [{"name": "ivan", "nonexistent": True}])

    assert nonexistent.value.errors[0].errmsg == ve.value.errors[0].errmsg


def test_private_field_is_hidden_from_the_schema():
    assert "bypass" not in json_schema(Internal)["properties"]


def test_private_field_default_is_applied():
    assert accept_params(InternalArgs, [{"name": "ivan"}]) == [{"name": "ivan", "bypass": False}]


def test_validate_allows_by_default():
    """`validate` checks data produced by middleware itself; `accept_params` is the API boundary."""
    assert dump(validate(Internal, {"name": "ivan", "bypass": True}), secrets=True) == {"name": "ivan", "bypass": True}

    with pytest.raises(ValidationErrors):
        validate(Internal, {"name": "ivan", "bypass": True}, private=False)


def test_model_instance_is_not_revalidated():
    """Internal callers that make the object themselves may set private fields."""
    assert accept_params(InternalArgs, [Internal(name="ivan", bypass=True)]) == [{"name": "ivan", "bypass": True}]


def test_validated_params_can_be_forwarded():
    """Middleware methods routinely forward their own validated params to another method.

    `accept_params` materializes every default, private fields included, so a forwarded dict always mentions
    them. That is not the caller specifying anything, so it must be accepted.
    """
    forwarded = accept_params(InternalArgs, [{"name": "ivan"}])
    assert forwarded == [{"name": "ivan", "bypass": False}]
    assert accept_params(InternalArgs, forwarded) == forwarded


def test_query_options_can_be_forwarded():
    """Regression: `audit.query` validates its params and forwards `query-options` to `auditbackend.query`."""
    options = accept_params(QueryArgs, [[], {"count": True}])[1]
    assert options["delete_invalid_rows"] is False
    assert accept_params(QueryArgs, [[], options]) == [[], options]


def test_hidden_field_stays_settable():
    """`hidden` only leaves the field out of the schema."""

    @model
    class Model:
        name: str
        undocumented: bool = Field(default=False, hidden=True)

    @model
    class Args:
        data: Model

    assert accept_params(Args, [{"name": "ivan", "undocumented": True}]) == [{"name": "ivan", "undocumented": True}]
    assert "undocumented" not in json_schema(Model)["properties"]


def test_not_required_private_field():

    @model
    class Model:
        name: str
        bypass: Private[bool] = NotRequired

    assert "bypass" not in json_schema(Model)["properties"]

    with pytest.raises(ValidationErrors) as ve:
        accept_params(model_args(Model), [{"name": "ivan", "bypass": True}])

    assert ve.value.errors[0].attribute == "data.bypass"
    assert accept_params(model_args(Model), [{"name": "ivan"}]) == [{"name": "ivan"}]


def test_not_required_field_keeps_its_limits():

    @model
    class Model:
        value: Private[Annotated[str, Limits(max_length=3)]] = NotRequired

    assert dump(validate(Model, {"value": "abc"}), secrets=True) == {"value": "abc"}

    with pytest.raises(ValidationErrors):
        dump(validate(Model, {"value": "abcd"}), secrets=True)


def test_subclass_may_override_the_default():
    """The default of the field itself counts, not the one of the parent."""

    @model
    class Child(Internal):
        bypass: Private[bool] = True

    assert accept_params(model_args(Child), [{"name": "ivan", "bypass": True}]) == [{"name": "ivan", "bypass": True}]

    with pytest.raises(ValidationErrors) as ve:
        accept_params(model_args(Child), [{"name": "ivan", "bypass": False}])

    assert ve.value.errors[0].attribute == "data.bypass"


def test_private_field_of_an_update():
    @model(update=True)
    class Update(Internal):
        pass

    with pytest.raises(ValidationErrors) as ve:
        accept_params(model_args(Update), [{"bypass": True}])

    assert ve.value.errors[0].attribute == "data.bypass"
    assert accept_params(model_args(Update), [{"name": "ivan"}]) == [{"name": "ivan"}]


def test_nested_private_field():
    @model
    class Options:
        delete_invalid_rows: Private[bool] = False

    @model
    class Query:
        options: Options = Field(default_factory=Options)

    @model
    class QueryArgs:
        data: Query

    with pytest.raises(ValidationErrors) as ve:
        accept_params(QueryArgs, [{"options": {"delete_invalid_rows": True}}])

    assert ve.value.errors[0].attribute == "data.options.delete_invalid_rows"
