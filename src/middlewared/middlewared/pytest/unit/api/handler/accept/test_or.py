from typing import Literal

import pytest

from middlewared.api.base import HttpUrl, model
from middlewared.api.base.handler.accept import accept_params
from middlewared.service_exception import ValidationErrors


@model
class Provider:
    endpoint: Literal[""] | HttpUrl


def test_discriminator_error():
    with pytest.raises(ValidationErrors) as ve:
        accept_params(Provider, ["google.com"])

    assert {e.attribute: e.errmsg for e in ve.value.errors} == {
        "endpoint": "Input should be '' or Value error, URL scheme should be 'http' or 'https'"
    }
