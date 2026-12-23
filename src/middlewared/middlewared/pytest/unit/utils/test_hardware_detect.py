"""The controller position of the platforms that report it through SES."""

from types import SimpleNamespace

import pytest
from truenas_pyenclosure.constants import ElementType

from middlewared.utils.hardware import detect


@pytest.fixture
def platform(monkeypatch):
    def run(product_name, *devices):
        system = SimpleNamespace(product_name=product_name, manufacturer="iXsystems", serial_number="A1-1")
        monkeypatch.setattr(detect, "cached_dmi", lambda: SimpleNamespace(system=system))
        monkeypatch.setattr(detect, "read_ses_devices", lambda hardware: devices)
        detect._detect_platform.cache_clear()
        return detect.detect_platform()

    yield run
    detect._detect_platform.cache_clear()


def ses_device(product, address="0:0:0:0", *descriptors):
    kind = ElementType.ENCLOSURE_SERVICES_CONTROLLER_ELECTRONICS
    elements = [SimpleNamespace(kind=kind, descriptor=descriptor) for descriptor in (None, *descriptors)]
    return SimpleNamespace(product=product, address=address, ses=SimpleNamespace(elements=elements))


@pytest.mark.parametrize(
    "product_name,product,expected",
    [
        ("TRUENAS-M60-HA", "4024Sp", ("ECHOWARP", "A")),
        ("TRUENAS-M60-HA", "4024Ss", ("ECHOWARP", "B")),
        ("TRUENAS-M60-HA", "H4102-J", ("ECHOWARP", "MANUAL")),
        ("TRUENAS-V160-HA", "4IXGA-NTBp", ("LUDICROUS", "A")),
        ("TRUENAS-V160-HA", "4IXGA-NTGs", ("LUDICROUS", "B")),
        ("TRUENAS-V260-HA", "4IXGA-NTGp", ("PLAID", "A")),
        ("TRUENAS-MINI-R", "SGPIOEnclosure", ("MANUAL", "MANUAL")),
        ("TRUENAS-R50", "eDrawer4048S1", ("MANUAL", "MANUAL")),
    ],
)
def test_node_by_ses_product(platform, product_name, product, expected):
    assert platform(product_name, ses_device("SGPIOEnclosure"), ses_device(product)) == expected


def test_x_series_node_is_the_controller_of_the_expander(platform, monkeypatch):
    addresses = {"0:0:1:0": "0x500a0b8000000010\n", "0:0:2:0": "0x500a0b8000000020\n"}
    monkeypatch.setattr(detect.pathlib.Path, "read_text", lambda path: addresses[path.parts[-3]], raising=True)
    shelf = ses_device("X2012", "0:0:1:0", "ESCE A_500a0b8000000011", "ESCE B_500a0b8000000019")
    head = ses_device("P3217-B", "0:0:2:0", "ESCE A_500a0b8000000029", "ESCE B_500a0b8000000021")
    assert platform("TRUENAS-X20-HA", shelf, head) == ("PUMA", "B")
    assert platform("TRUENAS-X20-HA", shelf) == ("PUMA", "MANUAL")
