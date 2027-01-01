import pytest

from middlewared.api.base import model
from middlewared.api.base.validation import Invalid
from middlewared.plugins.apps.schema_construction_utils import _make_index_validator


@model
class SimpleModel:
    value: int
    name: str


def test_error_names_the_item_and_its_field():
    validator = _make_index_validator([SimpleModel], 'TestModel')
    with pytest.raises(Invalid) as exc_info:
        validator([{'value': 'not_int', 'name': 'test'}])

    assert exc_info.value.errors == [((0, 'value'), 'Input should be a valid integer')]
