from middlewared.api.base import Field, model

__all__ = [
    "ConfigSaveArgs",
    "ConfigSaveResult",
    "ConfigUploadArgs",
    "ConfigUploadResult",
    "ConfigResetArgs",
    "ConfigResetResult",
]


@model
class ConfigSave:
    secretseed: bool = Field(
        default=True,
        description="Whether to include the secret seed in the configuration backup. The seed decrypts every password, "
        "private key and API key the backup contains, so treat a backup that includes it as a secret. A "
        "backup saved without it cannot be uploaded.",
    )
    pool_keys: bool = Field(
        default=False,
        description="Whether to include encryption keys for storage pools in the backup. IGNORED and deprecated; "
        "it does not apply on SCALE systems.",
    )
    root_authorized_keys: bool = Field(
        default=False,
        description="Whether to include root user's SSH authorized keys in the backup.",
    )


@model
class ConfigReset:
    reboot: bool = Field(default=True, description="Whether to reboot the system after resetting configuration.")


@model
class ConfigSaveArgs:
    options: ConfigSave = Field(
        default=ConfigSave(),
        description="Options controlling what data to include in the configuration backup.",
    )


@model
class ConfigSaveResult:
    result: None = Field(description="Returns `null` when the configuration backup is successfully created.")


@model
class ConfigUploadArgs:
    pass


@model
class ConfigUploadResult:
    result: None = Field(description="Returns `null` when the configuration file is successfully uploaded.")


@model
class ConfigResetArgs:
    options: ConfigReset = Field(
        default=ConfigReset(),
        description="Options controlling the configuration reset behavior.",
    )


@model
class ConfigResetResult:
    result: None = Field(description="Returns `null` when the configuration reset is successfully initiated.")
