from typing import Annotated

from middlewared.api.base import (
    Field,
    LongNonEmptyString,
    Multiline,
    NonEmptyString,
    Secret,
    model,
    single_argument_args,
)
from middlewared.utils.directoryservices.krb5_conf import KRB5ConfSection, parse_krb_aux_params

__all__ = [
    "KerberosEntry",
    "KerberosRealmEntry",
    "KerberosKeytabEntry",
    "KerberosUpdateArgs",
    "KerberosUpdateResult",
    "KerberosRealmCreateArgs",
    "KerberosRealmCreateResult",
    "KerberosRealmUpdateArgs",
    "KerberosRealmUpdateResult",
    "KerberosRealmDeleteArgs",
    "KerberosRealmDeleteResult",
    "KerberosKeytabCreateArgs",
    "KerberosKeytabCreateResult",
    "KerberosKeytabUpdateArgs",
    "KerberosKeytabUpdateResult",
    "KerberosKeytabDeleteArgs",
    "KerberosKeytabDeleteResult",
]


def validate_appdefaults(value: str) -> str:
    parse_krb_aux_params(KRB5ConfSection.APPDEFAULTS, {}, value)
    return value


def validate_libdefaults(value: str) -> str:
    parse_krb_aux_params(KRB5ConfSection.LIBDEFAULTS, {}, value)
    return value


@model
class KerberosEntry:
    id: int = Field(description="Unique identifier for the Kerberos configuration.")
    appdefaults_aux: Annotated[Multiline[str], validate_appdefaults] = Field(
        description=(
            "Advanced field for manually setting additional parameters inside the appdefaults section of the krb5.conf "
            "file. These are generally not required as the required krb5.conf settings are automatically detected and "
            "set for the environment. See manpage for MIT krb5.conf."
        ),
    )
    libdefaults_aux: Annotated[Multiline[str], validate_libdefaults] = Field(
        description=(
            "Advanced field for manually setting additional parameters inside the libdefaults section of the krb5.conf "
            "file. These are generally not required as the required krb5.conf settings are automatically detected and "
            "set for the environment. See manpage for MIT krb5.conf."
        ),
    )


@model
class KerberosRealmEntry:
    id: int = Field(description="Unique identifier for the Kerberos realm configuration.")
    realm: NonEmptyString = Field(
        description=(
            "Kerberos realm name. This is external to TrueNAS and is case-sensitive. The general convention for "
            "kerberos realms is that they are upper-case."
        ),
    )
    primary_kdc: NonEmptyString | None = Field(
        default=None,
        description=(
            "The master Kerberos domain controller for this realm. TrueNAS uses this as a fallback if it cannot get "
            "credentials because of an invalid password. This can help in environments where the domain uses a "
            "hub-and-spoke topology. Use this setting to reduce credential errors after TrueNAS automatically changes "
            "its machine password."
        ),
    )
    kdc: list[NonEmptyString] = Field(
        default=[],
        description=(
            "List of kerberos domain controllers. If the list is empty then the kerberos libraries will use DNS to look"
            " up KDCs. In some situations this is undesirable as kerberos libraries are, for intance, not active "
            "directory site aware and so may be suboptimal."
        ),
    )
    admin_server: list[NonEmptyString] = Field(
        default=[],
        description=(
            "List of kerberos admin servers. If the list is empty then the kerberos libraries will use DNS to look them"
            " up."
        ),
    )
    kpasswd_server: list[NonEmptyString] = Field(
        default=[],
        description=(
            "List of kerberos kpasswd servers. If the list is empty then DNS will be used to look them up if needed."
        ),
    )


@model
class KerberosKeytabEntry:
    id: int = Field(description="Unique identifier for the Kerberos keytab entry.")
    name: NonEmptyString = Field(
        description=(
            "Name of the kerberos keytab entry. This is an identifier for the keytab and not the name of the keytab "
            "file. Some names are used for internal purposes such as AD_MACHINE_ACCOUNT and IPA_MACHINE_ACCOUNT."
        ),
    )
    file: Secret[Multiline[LongNonEmptyString] | None] = Field(
        description="Base64 encoded kerberos keytab entries to append to the system keytab.",
    )


@single_argument_args("kerberos_update")
@model(update=True, omit=("id",))
class KerberosUpdateArgs(KerberosEntry):
    pass


@model
class KerberosUpdateResult:
    result: KerberosEntry = Field(description="The updated Kerberos configuration.")


@model(omit=("id",))
class KerberosRealmCreate(KerberosRealmEntry):
    pass


@model
class KerberosRealmCreateArgs:
    data: KerberosRealmCreate = Field(description="Kerberos realm configuration data for creation.")


@model
class KerberosRealmCreateResult:
    result: KerberosRealmEntry = Field(description="The created Kerberos realm configuration.")


@model(update=True)
class KerberosRealmUpdate(KerberosRealmCreate):
    pass


@model
class KerberosRealmUpdateArgs:
    id: int = Field(description="ID of the Kerberos realm to update.")
    data: KerberosRealmUpdate = Field(description="Updated Kerberos realm configuration data.")


@model
class KerberosRealmUpdateResult:
    result: KerberosRealmEntry = Field(description="The updated Kerberos realm configuration.")


@model
class KerberosRealmDeleteArgs:
    id: int = Field(description="ID of the Kerberos realm to delete.")


@model
class KerberosRealmDeleteResult:
    result: None = Field(description="Returns `null` when the Kerberos realm is successfully deleted.")


@model(omit=("id",))
class KerberosKeytabCreate(KerberosKeytabEntry):
    pass


@model
class KerberosKeytabCreateArgs:
    data: KerberosKeytabCreate = Field(description="Kerberos keytab configuration data for creation.")


@model
class KerberosKeytabCreateResult:
    result: KerberosKeytabEntry = Field(description="The created Kerberos keytab entry.")


@model(update=True)
class KerberosKeytabUpdate(KerberosKeytabCreate):
    pass


@model
class KerberosKeytabUpdateArgs:
    id: int = Field(description="ID of the Kerberos keytab entry to update.")
    data: KerberosKeytabUpdate = Field(description="Updated Kerberos keytab configuration data.")


@model
class KerberosKeytabUpdateResult:
    result: KerberosKeytabEntry = Field(description="The updated Kerberos keytab entry.")


@model
class KerberosKeytabDeleteArgs:
    id: int = Field(description="ID of the Kerberos keytab entry to delete.")


@model
class KerberosKeytabDeleteResult:
    result: None = Field(description="Returns `null` when the Kerberos keytab entry is successfully deleted.")
