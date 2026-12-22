from .base import SimpleService


class TruenasConnectdService(SimpleService):
    """
    truenas-connectd, the TrueNAS Connect daemon. It has no enable setting: tn_connect.connectd_sync starts it while
    TrueNAS Connect is configured and its network activity is allowed, and stops it otherwise.
    """

    name = "truenas_connectd"

    etc = ["truenas_connectd"]
    restartable = True
    may_run_on_standby = False

    systemd_unit = "truenas-connectd"
