def ipmi_identify(value):
    return {"data": {"verb": value["verb"]}}


upgrade = {"IpmiChassisIdentifyArgs": ipmi_identify}
