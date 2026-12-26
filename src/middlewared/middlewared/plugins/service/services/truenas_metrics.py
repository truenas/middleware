from .base import SimpleService


class TruenasMetricsService(SimpleService):
    name = "truenas_metrics"

    systemd_unit = "truenas_metrics"
    etc = ["truenas_metrics"]
    restartable = True
    may_run_on_standby = False
