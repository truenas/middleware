from typing import Annotated, Literal

import pytest

from middlewared.api.base import LongNonEmptyString, OneOf, model
from middlewared.api.base.handler.accept import accept_params
from middlewared.service_exception import ValidationErrors


@model
class Provider1:
    type: Literal["PROVIDER1"]
    credentials1: LongNonEmptyString


@model
class Provider2:
    type: Literal["PROVIDER2"]
    credentials2: LongNonEmptyString


@model
class DiscriminatorMethodArgs:
    data: Annotated[Provider1 | Provider2, OneOf("type")]


def test_discriminator_error():
    with pytest.raises(ValidationErrors) as ve:
        accept_params(DiscriminatorMethodArgs, [{}])

    assert {e.attribute: e.errmsg for e in ve.value.errors} == {"data.type": "Field required"}
