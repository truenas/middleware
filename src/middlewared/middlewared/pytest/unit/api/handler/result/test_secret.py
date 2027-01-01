from typing import Annotated, Literal, Union

import pytest

from middlewared.api.base import (
    Field,
    OneOf,
    Secret,
    model,
    single_argument_args,
    single_argument_result,
    validate,
)
from middlewared.api.base.handler.accept import accept_params
from middlewared.api.base.handler.redact import dump_params, redact
from middlewared.api.base.handler.result import serialize_result
from middlewared.service_exception import ValidationErrors


@pytest.mark.parametrize("expose_secrets,result", [
    (True, {"name": "ivan", "password": "pass"}),
    (False, {"name": "ivan", "password": "********"}),
])
def test_private_str(expose_secrets, result):
    @single_argument_result
    @model
    class MethodResult:
        name: str
        password: Secret[str]

    assert serialize_result(MethodResult, {"name": "ivan", "password": "pass"}, expose_secrets, False) == result


@pytest.mark.parametrize("args", [[{}], [{"password": "xxx"}]])
def test_private_update(args):
    @single_argument_args("data")
    @model(update=True)
    class UpdateArgs:
        password: Secret[str]

    assert accept_params(UpdateArgs, args) == args


@pytest.mark.parametrize("args,result", [
    ({"username": "ivan", "password": "xxx"}, {"username": "ivan", "password": "********"}),
    ({"username": 1, "password": "xxx"}, {"username": 1, "password": "********"}),
    ({"password": "xxx"}, {"password": "********"}),
])
def test_private_without_validation(args, result):
    @single_argument_args("data")
    @model
    class CreateArgs:
        username: str
        password: Secret[str]

    assert dump_params(CreateArgs, [args]) == [result]


def test_redact_nested():
    @model
    class UserModel:
        username: str
        password: Secret[str]

    @model
    class SystemModel:
        users: list[UserModel]

    assert redact(SystemModel, {
        "users": [
            {"username": "ivan", "password": "xxx"},
            {"username": "oleg", "password": "xxx"},
        ],
    }) == {
        "users": [
            {"username": "ivan", "password": "********"},
            {"username": "oleg", "password": "********"},
        ],
    }


def test_redact_type_discriminator():
    @model
    class FTPCredentialsModel:
        type: Literal["FTP"]
        user: Secret[str]
        pass_: Secret[str] = Field(api_name="pass")

    @model
    class WebDAVCredentialsModel:
        type: Literal["WEBDAV"]
        url: Secret[str]

    @model
    class ConnectionModel:
        name: str
        provider: Annotated[
            Union[FTPCredentialsModel, WebDAVCredentialsModel],
            OneOf("type"),
        ]

    assert redact(ConnectionModel, {
        "name": "Test",
        "provider": {
            "type": "FTP",
            "user": "john",
            "pass": "password",
        },
    }) == {
        "name": "Test",
        "provider": {
            "type": "FTP",
            "user": "********",
            "pass": "********",
        },
    }


def test_secret_union():
    @model
    class UserModel:
        username: str
        password: Secret[str] | None

    with pytest.raises(TypeError, match="make the whole field a `Secret`"):
        validate(UserModel, {"username": "ivan", "password": "pass"})


def test_redact_optional_model():
    """Test that secrets are removed from Optional[Model] fields"""
    @model
    class CredentialsModel:
        username: str
        password: Secret[str]

    @model
    class SystemModel:
        name: str
        credentials: CredentialsModel | None

    # Test with value present
    assert redact(SystemModel, {
        "name": "Test",
        "credentials": {
            "username": "john",
            "password": "secret123",
        },
    }) == {
        "name": "Test",
        "credentials": {
            "username": "john",
            "password": "********",
        },
    }

    # Test with None value
    assert redact(SystemModel, {
        "name": "Test",
        "credentials": None,
    }) == {
        "name": "Test",
        "credentials": None,
    }


def test_redact_non_discriminated_union():
    """Test that secrets are removed from non-discriminated Union types"""
    @model
    class FTPCredentialsModel:
        protocol: Literal["FTP"]
        user: Secret[str]

    @model
    class SSHCredentialsModel:
        protocol: Literal["SSH"]
        key: Secret[str]

    @model
    class ConnectionModel:
        name: str
        # Non-discriminated union - no Discriminator annotation
        credentials: Union[FTPCredentialsModel, SSHCredentialsModel]

    # Without discriminator, it should try the first matching model
    assert redact(ConnectionModel, {
        "name": "Test",
        "credentials": {
            "protocol": "FTP",
            "user": "john",
        },
    }) == {
        "name": "Test",
        "credentials": {
            "protocol": "FTP",
            "user": "********",
        },
    }


def test_redact_extra_fields():
    """Test that extra fields in value are preserved"""
    @model
    class UserModel:
        username: str
        password: Secret[str]

    # Value has extra fields not in model
    result = redact(UserModel, {
        "username": "john",
        "password": "secret123",
        "extra_field": "should_be_kept",
        "another_extra": {"nested": "data"},
    })

    assert result == {
        "username": "john",
        "password": "********",
        # Extra fields should be dropped since they're not in the model
    }


def test_redact_dict_of_models():
    """Test that secrets are removed from dict[str, Model] fields"""
    @model
    class CredentialsModel:
        username: str
        password: Secret[str]

    @model
    class SystemModel:
        name: str
        users: dict[str, CredentialsModel]

    assert redact(SystemModel, {
        "name": "Test",
        "users": {
            "admin": {
                "username": "admin",
                "password": "admin123",
            },
            "user": {
                "username": "user",
                "password": "user123",
            },
        },
    }) == {
        "name": "Test",
        "users": {
            "admin": {
                "username": "admin",
                "password": "********",
            },
            "user": {
                "username": "user",
                "password": "********",
            },
        },
    }


def test_redact_list_in_union():
    """Test that secrets are removed from list of models in a union"""
    @model
    class ItemModel:
        name: str
        secret: Secret[str]

    @model
    class ContainerModel:
        items: list[ItemModel] | None

    assert redact(ContainerModel, {
        "items": [
            {"name": "item1", "secret": "secret1"},
            {"name": "item2", "secret": "secret2"},
        ],
    }) == {
        "items": [
            {"name": "item1", "secret": "********"},
            {"name": "item2", "secret": "********"},
        ],
    }


def test_redact_deeply_nested():
    """Test deeply nested structures with secrets"""
    @model
    class InnerModel:
        value: str
        secret: Secret[str]

    @model
    class MiddleModel:
        inner: InnerModel
        items: list[InnerModel]

    @model
    class OuterModel:
        middle: MiddleModel

    assert redact(OuterModel, {
        "middle": {
            "inner": {
                "value": "test",
                "secret": "secret1",
            },
            "items": [
                {"value": "a", "secret": "secret2"},
                {"value": "b", "secret": "secret3"},
            ],
        },
    }) == {
        "middle": {
            "inner": {
                "value": "test",
                "secret": "********",
            },
            "items": [
                {"value": "a", "secret": "********"},
                {"value": "b", "secret": "********"},
            ],
        },
    }


def test_redact_union_with_none_in_discriminated():
    """Test discriminated union where value can be None"""
    @model
    class FTPModel:
        type: Literal["FTP"]
        password: Secret[str]

    @model
    class SSHModel:
        type: Literal["SSH"]
        key: Secret[str]

    @model
    class ConfigModel:
        connection: Annotated[Union[FTPModel, SSHModel], OneOf("type")] | None

    # Test with value
    assert redact(ConfigModel, {
        "connection": {
            "type": "FTP",
            "password": "secret",
        },
    }) == {
        "connection": {
            "type": "FTP",
            "password": "********",
        },
    }

    # Test with None
    assert redact(ConfigModel, {
        "connection": None,
    }) == {
        "connection": None,
    }


def test_crashes_without_fallback():
    @model
    class NestedModel:
        field: Literal["TEST"]

    @model
    class Model:
        child: Secret[NestedModel]

    with pytest.raises(ValidationErrors):
        serialize_result(Model, {
            "child": {
                "field": "TEST2",
            },
        }, False, False)


def test_fallback_works():
    @model
    class NestedModel:
        field: Literal["TEST"]

    @single_argument_result
    @model
    class MethodResult:
        child: Secret[NestedModel]

    assert serialize_result(MethodResult, {
        "child": {
            "field": "TEST2",
        },
    }, False, True) == {
        "child": "********",
    }


@model
class AuthEntry:
    id: int
    secret: Secret[str]
    discovery_auth: Literal["NONE", "CHAP"]


@model
class AuthQueryResult:
    result: list[AuthEntry]


@model
class AuthGetInstanceResult:
    result: AuthEntry


def test_fallback_redacts_a_list_of_entries():
    rows = [
        {"id": 1, "secret": "first", "discovery_auth": "NONE"},
        {"id": 2, "secret": "second", "discovery_auth": "BROKEN"},
    ]

    assert serialize_result(AuthQueryResult, rows, False, True) == [
        {"id": 1, "secret": "********", "discovery_auth": "NONE"},
        {"id": 2, "secret": "********", "discovery_auth": "BROKEN"},
    ]


def test_fallback_redacts_a_single_entry():
    row = {"id": 2, "secret": "second", "discovery_auth": "BROKEN"}

    assert serialize_result(AuthGetInstanceResult, row, False, True) == {
        "id": 2,
        "secret": "********",
        "discovery_auth": "BROKEN",
    }


def test_fallback_exposes_a_list_of_entries_to_full_admin():
    rows = [{"id": 2, "secret": "second", "discovery_auth": "BROKEN"}]

    assert serialize_result(AuthQueryResult, rows, True, True) == rows


@model
class ADIdmap:
    idmap_backend: Literal["AD"]
    name: str


@model
class LDAPIdmap:
    idmap_backend: Literal["LDAP"]
    name: str
    ldap_user_dn_password: Secret[str]


@model
class ADServiceConfig:
    service_type: Literal["ACTIVEDIRECTORY"]
    domain: str
    trusted_domains: list[Annotated[ADIdmap | LDAPIdmap, OneOf("idmap_backend")]] = []


@model
class LDAPServiceConfig:
    service_type: Literal["LDAP"]
    basedn: str
    bindpw: Secret[str]
    ldap_schema: Literal["RFC2307"]


@model
class ServiceEntry:
    timeout: int
    configuration: ADServiceConfig | LDAPServiceConfig = Field(discriminator="service_type")


@model
class ServiceConfigResult:
    result: ServiceEntry


@model
class ServiceUpdateArgs:
    data: ServiceEntry


def test_fallback_redacts_a_list_of_discriminated_union_items():
    value = {
        "timeout": "not-a-number",
        "configuration": {
            "service_type": "ACTIVEDIRECTORY",
            "domain": "ACME.INTERNAL",
            "trusted_domains": [{
                "idmap_backend": "LDAP",
                "name": "ACME",
                "ldap_user_dn_password": "canary",
            }],
        },
    }

    assert serialize_result(ServiceConfigResult, value, False, True) == {
        "timeout": "not-a-number",
        "configuration": {
            "service_type": "ACTIVEDIRECTORY",
            "domain": "ACME.INTERNAL",
            "trusted_domains": [{
                "idmap_backend": "LDAP",
                "name": "ACME",
                "ldap_user_dn_password": "********",
            }],
        },
    }


def test_fallback_resolves_a_union_declared_with_a_field_discriminator():
    value = {
        "timeout": 10,
        "configuration": {
            "service_type": "LDAP",
            "basedn": "dc=acme,dc=internal",
            "bindpw": "canary",
            "ldap_schema": "BROKEN",
        },
    }

    assert serialize_result(ServiceConfigResult, value, False, True) == {
        "timeout": 10,
        "configuration": {
            "service_type": "LDAP",
            "basedn": "dc=acme,dc=internal",
            "bindpw": "********",
            "ldap_schema": "BROKEN",
        },
    }


def test_dump_params_resolves_a_union_declared_with_a_field_discriminator():
    value = {
        "timeout": 10,
        "configuration": {
            "service_type": "LDAP",
            "basedn": "dc=acme,dc=internal",
            "bindpw": "canary",
            "ldap_schema": "BROKEN",
        },
    }

    assert dump_params(ServiceUpdateArgs, [value]) == [{
        "timeout": 10,
        "configuration": {
            "service_type": "LDAP",
            "basedn": "dc=acme,dc=internal",
            "bindpw": "********",
            "ldap_schema": "BROKEN",
        },
    }]


@model
class EmailCredential:
    username: str
    password: Secret[str]
    secondary_password: Secret[str] = Field(api_name="secondary-password", default="")


@model
class TokenCredential:
    scope: str
    token: Secret[str]


@model
class CredentialResult:
    result: EmailCredential | TokenCredential


def test_fallback_redacts_every_secret_of_an_unmatched_union():
    value = {"username": "ivan", "password": "canary", "secondary-password": "canary", "token": "canary"}

    assert serialize_result(CredentialResult, value, False, True) == {
        "username": "ivan",
        "password": "********",
        "secondary-password": "********",
        "token": "********",
    }
