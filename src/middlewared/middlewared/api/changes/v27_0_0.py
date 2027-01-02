REMOVED_GRAPHS = {"arcrate", "arcactualrate", "arcresult"}


def docker_update(value):
    old = value.pop("insecure_registry_mirrors", None), value.pop("secure_registry_mirrors", None)
    if old != (None, None):
        insecure, secure = old
        value["registry_mirrors"] = [
            *({"url": url, "insecure": True} for url in insecure or ()),
            *({"url": url, "insecure": False} for url in secure or ()),
        ]
    return value


def docker_entry(value):
    mirrors = value.pop("registry_mirrors")
    value["insecure_registry_mirrors"] = [m["url"] for m in mirrors if m["insecure"]]
    value["secure_registry_mirrors"] = [m["url"] for m in mirrors if not m["insecure"]]
    return value


def key_iterations(value):
    value["pbkdf2iters"] = max(1300000, value["pbkdf2iters"])
    return value


def replication_run(value):
    if "really_run" in value:
        value["options"] = {"really_run": value.pop("really_run")}
    return value


def reporting_graphs(value):
    value["graphs"] = [graph for graph in value["graphs"] if graph.get("name") not in REMOVED_GRAPHS]
    return value


def smb_update(value):
    if "enable_smb1" in value:
        value["minimum_protocol"] = "SMB1" if value.pop("enable_smb1") else "SMB2"
    return value


def smb_entry(value):
    value["enable_smb1"] = value.pop("minimum_protocol") == "SMB1"
    return value


def feature(value):
    if value["feature"] == "VM":
        value["feature"] = "VMS"
    return value


def login_result(value):
    if value["result"]["response_type"] in ("SCRAM_RESPONSE", "DENIED"):
        return {"result": {"response_type": "AUTH_ERR"}}
    return value


def general_entry(value):
    if isinstance(value["ui_certificate"], int):  # not when it is redacted
        value["ui_certificate"] = {"id": value["ui_certificate"]}
    return value


def result_true(value):
    return {"result": True}


upgrade = {
    "DockerUpdateArgs": docker_update,
    "PoolCreateEncryptionOptions": key_iterations,
    "PoolDatasetChangeKeyOptions": key_iterations,
    "ReplicationRunArgs": replication_run,
    "ReportingGetDataArgs": reporting_graphs,
    "ReportingNetdataGetDataArgs": reporting_graphs,
    "SMBUpdateArgs": smb_update,
    "SystemFeatureEnabledArgs": feature,
}

downgrade = {
    "AuthLoginExResult": login_result,
    "DockerEntry": docker_entry,
    "MailSendResult": result_true,
    "RemoteInfo": lambda value: value | {"codename": "<DEPRECATED>"},
    "SMBEntry": smb_entry,
    "SysInfo": lambda value: value | {"codename": "<DEPRECATED>"},
    "SystemGeneralEntry": general_entry,
    "TrueNASConnectEntry": lambda value: (
        {"ips": [], "interfaces": [], "interfaces_ips": [], "use_all_interfaces": False} | value
    ),
    "VMDeleteResult": result_true,
    "VMStatus": lambda value: value | {"domain_state": value["domain_state"] or "ERROR"},
}
