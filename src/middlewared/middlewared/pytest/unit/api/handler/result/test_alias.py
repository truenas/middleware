
from middlewared.api.base import Field, model
from middlewared.api.base.handler.result import serialize_result


def test_dump_by_alias():
    @model
    class AliasModel:
        field1_: int = Field(api_name='field1')
        field2: str
        field3_: bool = Field(api_name='field3', default=False)

    @model
    class AliasModelResult:
        result: AliasModel

    result = serialize_result(AliasModelResult, {'field1': 1, 'field2': 'two'}, True, False)
    assert result == {'field1': 1, 'field2': 'two', 'field3': False}
