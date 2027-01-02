import os
from typing import Annotated, Literal, TypeAlias

from middlewared.api.base import (
    Field,
    NonEmptyString,
    OneOf,
    OVHEndpoint,
    Secret,
    model,
    single_argument_args,
)

__all__ = [
    "ACMEDNSAuthenticatorCreate",
    "ACMEDNSAuthenticatorSchema",
    "ACMEDNSAuthenticatorUpdate",
    "DNSAuthenticatorEntry",
    "DNSAuthenticatorCreateArgs",
    "DNSAuthenticatorCreateResult",
    "DNSAuthenticatorUpdateArgs",
    "DNSAuthenticatorUpdateResult",
    "DNSAuthenticatorDeleteArgs",
    "DNSAuthenticatorDeleteResult",
    "DNSAuthenticatorAuthenticatorSchemasArgs",
    "DNSAuthenticatorAuthenticatorSchemasResult",
    "Route53SchemaArgs",
    "ACMECustomDNSAuthenticatorReturns",
    "CloudFlareSchemaArgs",
    "DigitalOceanSchemaArgs",
    "OVHSchemaArgs",
    "ShellSchemaArgs",
    "TrueNASConnectSchemaArgs",
]


def validate_file_path(value: str) -> str:
    if not os.path.isfile(value):
        raise ValueError("Path does not point to a file")
    return value


# Custom ACME DNS Authenticator Schemas


@model
class ACMECustomDNSAuthenticatorReturns:
    result: dict = Field(description="Custom DNS authenticator schema configuration.")


@model
class TrueNASConnectSchema:
    pass


@single_argument_args("attributes")
@model
class TrueNASConnectSchemaArgs(TrueNASConnectSchema):
    pass


@model
class CloudFlareSchema:
    authenticator: Literal["cloudflare"] = Field(description="DNS authenticator type identifier for Cloudflare.")
    cloudflare_email: NonEmptyString | None = Field(default=None, description="Cloudflare Email.")
    api_key: Secret[NonEmptyString | None] = Field(default=None, description="API Key.")
    api_token: Secret[NonEmptyString | None] = Field(default=None, description="API Token.")


@single_argument_args("attributes")
@model
class CloudFlareSchemaArgs(CloudFlareSchema):
    pass


@model
class DigitalOceanSchema:
    authenticator: Literal["digitalocean"] = Field(description="DNS authenticator type identifier for DigitalOcean.")
    digitalocean_token: Secret[NonEmptyString] = Field(description="DigitalOcean Token.")


@single_argument_args("attributes")
@model
class DigitalOceanSchemaArgs(DigitalOceanSchema):
    pass


@model
class OVHSchema:
    authenticator: Literal["OVH"] = Field(description="DNS authenticator type identifier for OVH.")
    application_key: NonEmptyString = Field(description="OVH Application Key.")
    application_secret: NonEmptyString = Field(description="OVH Application Secret.")
    consumer_key: NonEmptyString = Field(description="OVH Consumer Key.")
    endpoint: OVHEndpoint = Field(description="OVH Endpoint.")


@single_argument_args("attributes")
@model
class OVHSchemaArgs(OVHSchema):
    pass


@model
class Route53Schema:
    authenticator: Literal["route53"] = Field(description="DNS authenticator type identifier for AWS Route 53.")
    access_key_id: NonEmptyString = Field(description="AWS Access Key ID.")
    secret_access_key: NonEmptyString = Field(description="AWS Secret Access Key.")


@single_argument_args("attributes")
@model
class Route53SchemaArgs(Route53Schema):
    pass


@model
class ShellSchema:
    authenticator: Literal["shell"] = Field(description="DNS authenticator type identifier for custom shell scripts.")
    script: Annotated[str, validate_file_path] = Field(description="Authentication Script.")
    user: NonEmptyString = Field(default="nobody", description="Running user.")
    timeout: int = Field(ge=5, default=60, description="Script Timeout.")
    delay: int = Field(ge=10, default=60, description="Propagation delay.")


@single_argument_args("attributes")
@model
class ShellSchemaArgs(ShellSchema):
    pass


AuthType: TypeAlias = Annotated[
    CloudFlareSchema | DigitalOceanSchema | OVHSchema | Route53Schema | ShellSchema, OneOf("authenticator")
]


# ACME DNS Authenticator


@model
class DNSAuthenticatorEntry:
    id: int = Field(description="Unique identifier for the DNS authenticator.")
    attributes: Secret[AuthType] = Field(
        description="Authentication credentials and configuration (masked for security).",
    )
    name: str = Field(description="Human-readable name for the DNS authenticator.")


@model
class ACMEDNSAuthenticatorCreate:
    attributes: AuthType = Field(description="Authentication credentials and configuration for the DNS provider.")
    name: str = Field(description="Human-readable name for the DNS authenticator.")


@model
class DNSAuthenticatorCreateArgs:
    dns_authenticator_create: ACMEDNSAuthenticatorCreate = Field(description="DNS authenticator creation parameters.")


@model
class DNSAuthenticatorCreateResult:
    result: DNSAuthenticatorEntry = Field(description="The created DNS authenticator configuration.")


@model(update=True)
class ACMEDNSAuthenticatorUpdate(ACMEDNSAuthenticatorCreate):
    pass


@model
class DNSAuthenticatorUpdateArgs:
    id: int = Field(description="ID of the DNS authenticator to update.")
    dns_authenticator_update: ACMEDNSAuthenticatorUpdate = Field(
        description="Updated DNS authenticator configuration data.",
    )


@model
class DNSAuthenticatorUpdateResult:
    result: DNSAuthenticatorEntry = Field(description="The updated DNS authenticator configuration.")


@model
class DNSAuthenticatorDeleteArgs:
    id: int = Field(description="ID of the DNS authenticator to delete.")


@model
class DNSAuthenticatorDeleteResult:
    result: bool = Field(description="Returns `true` when the DNS authenticator is successfully deleted.")


@model(unknown="keep")
class ACMEDNSAuthenticatorAttributeSchema:
    name: str = Field(api_name="_name_", description="Internal name of the schema attribute.")
    title: str = Field(description="Human-readable title for the schema attribute.")
    required: bool = Field(
        api_name="_required_", description="Whether this attribute is required for the authenticator."
    )


@model
class ACMEDNSAuthenticatorSchema:
    key: str = Field(description="Unique identifier for the DNS authenticator type.")
    schema_: ACMEDNSAuthenticatorAttributeSchema = Field(
        api_name="schema",
        description="Schema definition for the authenticator's required attributes.",
    )


@model
class DNSAuthenticatorAuthenticatorSchemasArgs:
    pass


@model
class DNSAuthenticatorAuthenticatorSchemasResult:
    result: list[ACMEDNSAuthenticatorSchema] = Field(
        description="Available DNS authenticator schemas with their configuration requirements.",
    )
