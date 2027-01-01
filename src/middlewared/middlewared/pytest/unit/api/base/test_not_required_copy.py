import copy
import pickle

import pytest

from middlewared.api.base import Field, NotRequired, dump, model


@model
class NotRequiredModel:
    required: str
    optional: str = Field(default=NotRequired)


@model
class OuterModel:
    inner: NotRequiredModel


@pytest.mark.parametrize("clone", [copy.copy, copy.deepcopy, lambda v: pickle.loads(pickle.dumps(v))])
def test_sentinel_survives_cloning(clone):
    """`dump` leaves out fields without a value by identity, so a copy must be the same object."""
    assert clone(NotRequired) is NotRequired


@pytest.mark.parametrize("clone", [copy.copy, copy.deepcopy, lambda v: pickle.loads(pickle.dumps(v))])
def test_cloned_model_excludes_unset_fields(clone):
    assert dump(clone(NotRequiredModel(required="value"))) == {"required": "value"}


def test_deepcopied_nested_model_excludes_unset_fields():
    outer = copy.deepcopy(OuterModel(inner=NotRequiredModel(required="value")))
    assert dump(outer) == {"inner": {"required": "value"}}
