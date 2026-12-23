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
from types import MappingProxyType

from pyudev import Context
from truenas_pyenclosure.constants import ElementType
from truenas_pyenclosure.snapshot import EnclosureDevice, take_snapshot
from truenas_pyipmi.errors import IpmiError
from truenas_pyipmi.transport import open_bmc, send_command

from middlewared.utils.dmi import cached_dmi

# fmt: off

logger = logging.getLogger(__name__)

# The controller of the M-series and the V-series that has each SES product. The last letter
# is p for the primary controller (A) and s for the secondary controller (B). The 4IXGA backplane
# reports NTB on the original V-series board and NTG on the 4IXGA_PEX89032 (X710) board.
NODE_BY_SES_PRODUCT = MappingProxyType({
    '4024Sp': 'A', '4024Ss': 'B',
    '4IXGA-NTBp': 'A', '4IXGA-NTBs': 'B',
    '4IXGA-NTGp': 'A', '4IXGA-NTGs': 'B',
})
# The SES products of the X-series itself. A shelf must not decide which controller this is.
X_SERIES_SES_PRODUCTS = ('P3215-O', 'P3217-B')


class NodeUnknownError(Exception):
    pass


def ask_bmc(hardware: str, netfn: int, command: int, data: bytes = b'') -> int:
    """Return the last byte of the reply of the BMC."""
    try:
        with open_bmc() as fd:
            return send_command(fd, netfn, command, data, timeout=2.0)[-1]
    except (IpmiError, OSError, IndexError) as e:
        logger.error('%s: failed to read the controller position from the BMC: %r', hardware, e)
        raise NodeUnknownError(hardware) from e


def read_ses_devices(hardware: str) -> tuple[EnclosureDevice, ...]:
    snapshot = take_snapshot()
    for problem in snapshot.problems:
        logger.warning('%s: enclosure problem: %s', hardware, problem)
    return snapshot.devices


def node_by_ses_product(hardware: str) -> str:
    nodes = (NODE_BY_SES_PRODUCT.get(device.product) for device in read_ses_devices(hardware))
    return next((node for node in nodes if node), 'MANUAL')


def x_series_node(device: EnclosureDevice) -> str | None:
    """Return the controller that `device` belongs to.

    The enclosure lists the SES address of each controller, which is the SAS address of its expander plus 1.
    """
    sas_address = pathlib.Path(f'/sys/class/enclosure/{device.address}/device/sas_address').read_text()
    for element in device.ses.elements:
        if (
            element.kind == ElementType.ENCLOSURE_SERVICES_CONTROLLER_ELECTRONICS
            and element.descriptor is not None
            and element.descriptor.startswith(('ESCE A_', 'ESCE B_'))
            and int(element.descriptor[7:], 16) - 1 == int(sas_address, 16)
        ):
            return element.descriptor[5]
    return None


def detect_platform() -> tuple[str, str]:
    try:
        return _detect_platform()
    except NodeUnknownError as e:
        # `_detect_platform` does not cache this, so the next call asks the BMC again
        return e.args[0], 'MANUAL'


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
        return HARDWARE, node_by_ses_product(HARDWARE)
    elif product.startswith('TRUENAS-M') and not product.startswith('TRUENAS-MINI'):
        HARDWARE = 'ECHOWARP'
        return HARDWARE, node_by_ses_product(HARDWARE)
    elif product.startswith('TRUENAS-X'):
        HARDWARE = 'PUMA'
        for device in read_ses_devices(HARDWARE):
            if device.product in X_SERIES_SES_PRODUCTS and (node := x_series_node(device)):
                return HARDWARE, node
        return HARDWARE, NODE

    # users run TrueNAS on all kinds of exotic hardware. Most of the time, the
    # exotic hardware doesn't respond to standards conforming requests. Furthermore,
    # only our HA appliances have two controllers so no reason to ask the hardware.
    return HARDWARE, NODE
