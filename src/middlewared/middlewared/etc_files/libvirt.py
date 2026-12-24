import os
from typing import TYPE_CHECKING

from middlewared.plugins.container.lifecycle import apply_idmapped_root_acl
from middlewared.utils.io import write_if_changed

if TYPE_CHECKING:
    from middlewared.main import Middleware
    from middlewared.plugins.etc import EtcService


LIBVIRTD_CONF_PATH = "/etc/libvirt/libvirtd.conf"


def render(service: 'EtcService', middleware: 'Middleware') -> None:
    os.makedirs("/run/truenas_libvirt", exist_ok=True)
    apply_idmapped_root_acl()
    write_if_changed(LIBVIRTD_CONF_PATH, 'unix_sock_dir = "/run/truenas_libvirt"')
