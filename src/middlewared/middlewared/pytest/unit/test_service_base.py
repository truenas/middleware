from unittest.mock import patch

import pytest

from middlewared.api import api_method
from middlewared.api.base import model
from middlewared.api.current import QueryArgs
from middlewared.service import Service


# Mock check_model_module to allow models in test file
@patch('middlewared.api.base.decorator.check_model_module')
def test_valid_service_method_names(mock_check_model):
    """Test that valid service method names pass validation during class creation"""
    @model
    class TestGetDataArgs:
        filter: str = ''

    @model
    class TestGetDataResult:
        result: dict

    @model
    class TestUpdateDataArgs:
        data: dict

    @model
    class TestUpdateDataResult:
        result: dict

    @model
    class TestCreateArgs:
        data: dict

    @model
    class TestCreateResult:
        result: dict

    class TestService(Service):
        class Config:
            namespace = 'test'

        @api_method(
            TestGetDataArgs,
            TestGetDataResult,
            roles=['READONLY_ADMIN']
        )
        def get_data(self):
            return {'data': 'test'}

        @api_method(
            TestUpdateDataArgs,
            TestUpdateDataResult,
            roles=['FULL_ADMIN']
        )
        def update_data(self):
            return {'status': 'updated'}

        @api_method(
            TestCreateArgs,
            TestCreateResult,
            roles=['FULL_ADMIN']
        )
        def do_create(self):
            return {'status': 'created'}


@patch('middlewared.api.base.decorator.check_model_module')
def test_invalid_service_method_names(mock_check_model):
    """Test that invalid service method names raise RuntimeError during class creation"""
    @model
    class WrongNameArgs:
        filter: str = ''

    @model
    class WrongNameResult:
        result: dict

    with pytest.raises(RuntimeError, match="has incorrect accepts class name"):
        class InvalidService(Service):
            class Config:
                namespace = 'invalid'

            @api_method(
                WrongNameArgs,
                WrongNameResult,
                roles=['READONLY_ADMIN']
            )
            def get_data(self):
                return {'data': 'test'}


@patch('middlewared.api.base.decorator.check_model_module')
def test_service_with_query_args(mock_check_model):
    """Test that services using QueryArgs pass validation during class creation"""
    @model
    class TestServiceWithQueryArgsGetDataResult:
        result: dict

    class TestServiceWithQueryArgs(Service):
        class Config:
            namespace = 'test_query'

        @api_method(
            QueryArgs,
            TestServiceWithQueryArgsGetDataResult,
            roles=['READONLY_ADMIN']
        )
        def get_data(self):
            return {'data': 'test'}


@patch('middlewared.api.base.decorator.check_model_module')
def test_service_with_private_method(mock_check_model):
    """Test that private methods are skipped during validation on class creation"""
    @model
    class TestServiceWithPrivateMethodGetDataArgs:
        filter: str = ''

    @model
    class TestServiceWithPrivateMethodGetDataResult:
        result: dict

    class TestServiceWithPrivateMethod(Service):
        class Config:
            namespace = 'test_private'

        @api_method(
            TestServiceWithPrivateMethodGetDataArgs,
            TestServiceWithPrivateMethodGetDataResult,
            private=True
        )
        def _get_data(self):
            return {'data': 'test'}
