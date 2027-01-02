import pytest

from middlewared.api.base import validate
from middlewared.api.current import ZFSResourceCreateProperties, ZFSResourceSetProperties
from middlewared.service_exception import ValidationErrors


def test_set_accepts_auto_refreservation():
    assert ZFSResourceSetProperties(refreservation="auto").refreservation == "auto"


def test_set_parses_refreservation_size():
    assert ZFSResourceSetProperties(refreservation="1G").refreservation == 1073741824


def test_create_accepts_auto_refreservation():
    assert ZFSResourceCreateProperties(refreservation="auto").refreservation == "auto"


def test_create_parses_refreservation_size():
    assert ZFSResourceCreateProperties(refreservation="1G").refreservation == 1073741824


@pytest.mark.parametrize(
    "properties",
    [{"refreservation": "bogus"}, {"refreservation": -1}],
)
def test_create_rejects(properties):
    with pytest.raises(ValidationErrors) as exc_info:
        validate(ZFSResourceCreateProperties, properties)
    assert exc_info.value.errors[0].attribute == next(iter(properties))
