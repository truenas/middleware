# Copyright (c) - iXsystems Inc. dba TrueNAS
#
# Licensed under the terms of the TrueNAS Enterprise License Agreement
# See the file LICENSE.IX for complete terms and conditions

"""Which HA platform is this, and which node of it.

The platform team owns these rules -- the codenames, the DMI strings, the SES
product suffixes and the MCU bit math are all facts about shipped hardware,
not choices this package makes.
"""

from functools import cache
import logging
import pathlib

from pyudev import Context
from truenas_pydmi.models import PLATFORM_PREFIXES
from truenas_pyipmi.errors import IpmiError
from truenas_pyipmi.transport import open_bmc, send_command

from middlewared.plugins.enclosure_.ses_enclosures2 import get_ses_enclosures
from middlewared.utils.dmi import cached_dmi

# fmt: off

logger = logging.getLogger(__name__)


class NodeUnknownError(Exception):
    def __init__(self, hardware: str) -> None:
        super().__init__(hardware)
        self.hardware = hardware


def ask_bmc(hardware: str, netfn: int, command: int, data: bytes = b'') -> int:
    """Return the last byte of the reply of the BMC."""
    try:
        with open_bmc() as fd:
            return send_command(fd, netfn, command, data, timeout=2.0)[-1]
    except (IpmiError, OSError, IndexError) as e:
        logger.error('%s: failed to read the controller position from the BMC: %r', hardware, e)
        raise NodeUnknownError(hardware) from e


def detect_platform() -> tuple[str, str]:
    try:
        return _detect_platform()
    except NodeUnknownError as e:
        # `_detect_platform` does not cache this, so the next call asks the BMC again
        return e.hardware, 'MANUAL'


@cache
def _detect_platform() -> tuple[str, str]:
    HARDWARE = NODE = 'MANUAL'
    dmi = cached_dmi().system
    if dmi is None or not dmi.product_name:
        # no reason to continue since we've got no path forward
        return HARDWARE, NODE
    product = dmi.product_name
    if dmi.manufacturer == 'QEMU':
        serial = dmi.serial_number
        if not serial.startswith('ha') and not serial.endswith(('_c1', '_c2')):
            # truenas is often installed in KVM so we need to check our specific
            # strings in DMI and bail out early here
            return HARDWARE, NODE
        else:
            HARDWARE = 'IXKVM'
            NODE = 'A' if serial[-1] == '1' else 'B'
            return HARDWARE, NODE
    elif product == 'BHYVE':
        # bhyve host configures a scsi_generic device that when sent an inquiry will
        # respond with a string that we use to determine the position of the node
        ctx = Context()
        for i in ctx.list_devices(subsystem='scsi_generic'):
            if (model := i.attributes.get('device/model')) is not None:
                model = model.decode().strip() if isinstance(model, bytes) else model.strip()
                if model == 'TrueNAS_A':
                    NODE = 'A'
                    HARDWARE = 'BHYVE'
                    break
                elif model == 'TrueNAS_B':
                    NODE = 'B'
                    HARDWARE = 'BHYVE'
                    break

        return HARDWARE, NODE
    elif product.startswith('TRUENAS-F'):
        HARDWARE = 'LAJOLLA2'
        # Viking info via VSS2249RQ Management Over IPMI document Section 5.5 page 15
        NODE = 'B' if ask_bmc(HARDWARE, 0x3c, 0x0e) & 0x0f else 'A'
        return HARDWARE, NODE
    elif product.startswith('TRUENAS-H'):
        HARDWARE = 'SUBLIGHT'
        # (platform team has documentation if needed)
        # Bit 1 of 10th byte is 1 when "primary" controller from MCU 0xb2
        NODE = 'A' if ask_bmc(HARDWARE, 0x06, 0x52, bytes((0x0b, 0xb2, 9, 0))) & 1 else 'B'
        return HARDWARE, NODE
    elif product.startswith('TRUENAS-V'):
        # HARDWARE depends on whether V1XX or V2XX
        match product[9]:
            case '1':
                HARDWARE = 'LUDICROUS'
            case '2':
                HARDWARE = 'PLAID'
            case _:
                return HARDWARE, NODE
        # 4IXGA backplane reports its SES product as NTB on the original
        # V-Series board and NTG on the new 4IXGA_PEX89032 (X710) board.
        # Both variants use the same -p/-s suffix to identify primary (A)
        # vs secondary (B) controller position.
        for s in get_ses_enclosures(False):
            if s.vendor == 'ECStream':
                if s.product in ('4IXGA-NTBp', '4IXGA-NTGp'):
                    NODE = 'A'
                    break
                elif s.product in ('4IXGA-NTBs', '4IXGA-NTGs'):
                    NODE = 'B'
                    break
        return HARDWARE, NODE
    elif not product.startswith(PLATFORM_PREFIXES):
        # users run TrueNAS on all kinds of exotic hardware. Most of the time, the
        # exotic hardware doesn't respond to standards conforming requests. Furthermore,
        # the enclosure feature is specific to our HA appliances so no reason to continue
        # down this path.
        return HARDWARE, NODE

    for enc in get_ses_enclosures(False):
        if enc.is_mseries:
            HARDWARE = 'ECHOWARP'
            if enc.product == '4024Sp':
                return HARDWARE, 'A'
            elif enc.product == '4024Ss':
                return HARDWARE, 'B'
        elif enc.is_xseries:
            HARDWARE = 'PUMA'
            esce = enc.elements.get('Enclosure Services Controller Electronics', {})
            for i in esce.values():
                if i['descriptor'].startswith(('ESCE A_', 'ESCE B_')):
                    node = i['descriptor'][5]
                    # We then cast the SES address (deduced from SES VPD pages)
                    # to an integer and subtract 1. Then cast it back to hexadecimal.
                    # We then compare if the SAS expander's SAS address is the same
                    # as the SAS expanders SES address.
                    ses_addr = hex(int(i['descriptor'][7:].strip(), 16) - 1)
                    sas_addr = pathlib.Path(
                        f'/sys/class/enclosure/{enc.pci}/device/sas_address'
                    ).read_text().strip()
                    if ses_addr == sas_addr:
                        return HARDWARE, node

    return HARDWARE, NODE
