import pytest

from middlewared.api.base import (
    Field,
    model,
    single_argument_args,
    single_argument_result,
)
from middlewared.api.base.handler.accept import accept_params
from middlewared.api.base.handler.result import serialize_result
from middlewared.api.v28_0_0.pool_snapshottask import PoolSnapshotTaskCron
from middlewared.service_exception import ValidationErrors


@model
class Object:
    id: int
    name: str
    count: int = 0


@model(omit=("id",))
class CreateObject(Object):
    pass


@model(update=True)
class UpdateObject(CreateObject):
    pass


@model
class UpdateArgs:
    id: int
    data: UpdateObject


@pytest.mark.parametrize("data", [
    {},
    {"name": "Ivan"},
    {"count": 0},
    {"count": 1},
])
def test_for_update(data):
    assert accept_params(UpdateArgs, [1, data]) == [1, data]


def test_single_argument_args():
    @single_argument_args("param")
    @model
    class MethodArgs:
        name: str
        count: int = 1

    assert accept_params(MethodArgs, [{"name": "ivan"}]) == [{"name": "ivan", "count": 1}]


def test_single_argument_args_required():
    @single_argument_args("param")
    @model
    class MethodArgs:
        name: str
        count: int = 1

    with pytest.raises(ValidationErrors, match="param: Field required"):
        accept_params(MethodArgs, [])


def test_single_argument_args_not_required():
    @single_argument_args("param")
    @model
    class MethodArgs:
        name: str = Field(default_factory=lambda: "not required")
        count: int = 1

    assert accept_params(MethodArgs, []) == [{"name": "not required", "count": 1}]


def test_single_argument_args_error():
    @single_argument_args("param")
    @model
    class MethodArgs:
        name: str
        count: int = 1

    with pytest.raises(ValidationErrors) as ve:
        accept_params(MethodArgs, [{"name": 1}])

    assert ve.value.errors[0].attribute == "param.name"


def test_single_argument_result():
    @single_argument_result
    @model
    class MethodResult:
        name: str
        count: int

    assert serialize_result(MethodResult, {"name": "ivan", "count": 1}, True, False) == {"name": "ivan", "count": 1}


def test_update_with_cron():
    @model
    class CreateObjectWithCron:
        schedule: PoolSnapshotTaskCron = Field(default_factory=PoolSnapshotTaskCron)

    @model(update=True)
    class UpdateObjectWithCron(CreateObjectWithCron):
        pass

    @model
    class UpdateWithCronArgs:
        id: int
        data: UpdateObjectWithCron

    assert accept_params(UpdateWithCronArgs, [1, {}]) == [1, {}]


def test_update_with_alias():
    @model
    class CreateObjectWithAlias:
        pass_: str = Field(api_name="pass")

    @model(update=True)
    class UpdateObjectWithAlias(CreateObjectWithAlias):
        pass

    @model
    class UpdateWithAliasArgs:
        id: int
        data: UpdateObjectWithAlias

    assert accept_params(UpdateWithAliasArgs, [1, {"pass": "1"}]) == [1, {"pass": "1"}]


