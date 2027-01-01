from middlewared.api.base import SECRET_VALUE, Field, Secret, dump, model
from middlewared.api.base.jsonschema import json_schema


@model
class SecretDefaults:
    flag: Secret[bool] = Field(default=False)
    count: Secret[int] = Field(default=10000)
    text: Secret[str] = Field(default="")


def test_default_of_a_secret_is_hidden():
    assert dump(SecretDefaults())["text"] == SECRET_VALUE
    assert dump(SecretDefaults(), secrets=True)["text"] == ""
    assert "10000" not in repr(SecretDefaults())


def test_secret_default_documents_its_value_in_json_schema():
    """The JSON schema documents a default as its value, not its redacted display."""
    properties = json_schema(SecretDefaults)["properties"]
    assert properties["flag"]["default"] is False
    assert properties["count"]["default"] == 10000
    assert properties["text"]["default"] == ""
