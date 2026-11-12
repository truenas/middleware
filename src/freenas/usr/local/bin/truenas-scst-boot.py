#!/usr/bin/env python3
"""Keep scst disabled at boot in a new boot environment where it must not start at boot.

Runs chrooted inside the new boot environment partway through an upgrade, after the installer
has enabled the units listed in the old /data/user-services.json. Older middleware recorded scst
there as enabled even on HA (where middleware starts it from vrrp_master / vrrp_backup), so the
first boot of the new environment would start it before middleware could disable it.

Neither middleware nor the license daemon runs here, so the license cannot be consulted. HA is
instead judged from the stored ALUA flag together with the hardware platform: ALUA is the case
where an early start breaks the standby, and the platform check keeps a stray ALUA flag on a
single node from disabling scst there.
"""

import subprocess
import sys

from middlewared.plugins.failover_.detect_utils import detect_platform
from middlewared.utils.db import query_config_table


def scst_blocked_at_boot():
    config = query_config_table(
        "services_iscsitargetglobalconfiguration", prefix="iscsi_"
    )
    return bool(config["alua"]) and detect_platform()[0] != "MANUAL"


def main():
    # If the check raises, the script exits non-zero and leaves scst unchanged.
    if scst_blocked_at_boot():
        return subprocess.run(["systemctl", "disable", "scst"], check=False).returncode
    return 0


if __name__ == "__main__":
    sys.exit(main())
