def allow_path_conflicts(value):
    # Older clients could not ask for it and were never refused.
    value["options"]["force_path_conflicts"] = True
    return value


def feature(value):
    if value["feature"] == "VM":
        value["feature"] = "VMS"
    return value


def snapshot_rename(value):
    # Older clients could not ask for it and were never refused.
    value["data"]["force"] = True
    return value


def snapshot_clone(value):
    properties = value["data"].get("properties") or {}
    value["data"]["properties"] = {k: v for k, v in properties.items() if ":" not in k}
    value["data"]["user_properties"] = {k: str(v) for k, v in properties.items() if ":" in k}
    return value


def app_entry(value):
    if value.get("state") == "ERROR":
        value["state"] = "CRASHED"
    for key in ("version", "human_version"):
        if key in value and value[key] is None:
            value[key] = "unknown"
    return value


def user_info(value):
    value["two_factor_config"] = value["two_factor_config"] or {}
    return value


def interface_entry(value):
    # These were left out when they had no value.
    optional = ("fec_mode", "lag_protocol", "enable_learning")
    return {k: v for k, v in value.items() if v is not None or k not in optional}


upgrade = dict.fromkeys(
    (
        "AppCreateArgs",
        "AppUpdateArgs",
        "AppUpgradeArgs",
        "AppUpgradeBulkEntry",
        "CloudSyncCreateArgs",
        "CloudSyncUpdateArgs",
        "ContainerDeviceCreateArgs",
        "ContainerDeviceUpdateArgs",
        "RsyncTaskCreateArgs",
        "RsyncTaskUpdateArgs",
        "SharingNFSCreateArgs",
        "SharingNFSUpdateArgs",
        "SharingS3CreateArgs",
        "SharingS3UpdateArgs",
        "SharingSMBCreateArgs",
        "SharingSMBUpdateArgs",
        "SharingWebshareCreateArgs",
        "SharingWebshareUpdateArgs",
    ),
    allow_path_conflicts,
) | {
    "SystemFeatureEnabledArgs": feature,
    "ZFSResourceSnapshotCloneArgs": snapshot_clone,
    "ZFSResourceSnapshotRenameArgs": snapshot_rename,
}

downgrade = {
    "AppEntry": app_entry,
    "AuthUserInfo": user_info,
    "FailoverEntry": lambda value: value | {"master": True},
    "InterfaceEntry": interface_entry,
    "SNMPEntry": lambda value: value | {"loglevel": 4},
}
