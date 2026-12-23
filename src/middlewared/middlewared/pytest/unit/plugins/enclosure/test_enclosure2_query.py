# Copyright (c) - iXsystems Inc. dba TrueNAS
#
# Licensed under the terms of the TrueNAS Enterprise License Agreement
# See the file LICENSE.IX for complete terms and conditions

"""`enclosure2` on systems that were recorded with the capture tool of `truenas_pyenclosure`.

A capture has everything that the library reads from a system and the answer of `enclosure2.query` at that time. The
library has a capture of each platform and tests the bays of all of them, so there are only a few here: a system with
SES bays and NVMe bays (M50), one with a JBOD (V140) and one without an SES device (F60).
"""

from dataclasses import replace
import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from truenas_pyenclosure.errors import LightRefusedError
from truenas_pyenclosure.identify import set_identify
from truenas_pyenclosure.snapshot import capture_from_json, parse_capture
from truenas_pyipmi.errors import BmcTimeoutError

from middlewared.plugins.enclosure_ import enclosure2
from middlewared.pytest.unit.middleware import Middleware
from middlewared.service_exception import CallError, ValidationError

CAPTURES = Path(__file__).parent / "captures"
JBOF = {
    "id": "0f0e0d0c",
    "name": "ES24N JBoF Enclosure",
    "model": "ES24N",
    "controller": False,
    "should_ignore": False,
}


def with_number_keys(obj):
    """JSON has only text keys, but the bays and the sensors have numbers as keys inside of middleware."""
    return {int(k): v for k, v in obj.items()} if obj and all(k.isdigit() for k in obj) else obj


def recorded_answer(name):
    return json.loads((CAPTURES / f"{name}.json").read_text(), object_hook=with_number_keys)["enclosure2_query"]


@pytest.fixture
def service(monkeypatch):
    def build(name):
        snapshot = parse_capture(capture_from_json((CAPTURES / f"{name}.json").read_text()))
        monkeypatch.setattr(enclosure2, "take_snapshot", Mock(return_value=snapshot))
        monkeypatch.setattr(enclosure2, "set_identify", Mock())
        middleware = Middleware()
        middleware["truenas.is_ix_hardware"] = Mock(return_value=True)
        middleware["enclosure.label.get_all"] = Mock(return_value={})
        middleware["enclosure2.map_jbof"] = Mock(return_value=[])
        middleware["enclosure2.jbof_set_slot_status"] = Mock(return_value=None)
        middleware["failover.licensed"] = Mock(return_value=False)
        middleware["failover.call_remote"] = Mock(return_value=None)
        return enclosure2.Enclosure2Service(middleware)

    return build


def set_light(service, enclosure_id, slot, status="ON"):
    return service.set_slot_status({"enclosure_id": enclosure_id, "slot": slot, "status": status})


@pytest.mark.parametrize("name", [path.stem for path in sorted(CAPTURES.glob("*.json"))])
def test_query_gives_the_recorded_answer(service, name):
    assert service(name).query() == recorded_answer(name)


def test_status_and_text_can_come_from_a_different_slot(service):
    """The platform team gave us layouts in which a bay has the drive of one slot and the status of a different one."""
    service("m50")
    enclosure = enclosure2.resolve(enclosure2.take_snapshot()).enclosures[0]
    bay = enclosure.bays[0]
    other = replace(bay.ses_slot.status_element, descriptor="other slot")
    changed = replace(enclosure, bays=(replace(bay, ses_slot=replace(bay.ses_slot, status_element=other)),))
    row = enclosure2.make_entry(changed, "TRUENAS-M50-HA")["elements"]["Array Device Slot"][bay.number]
    assert row["descriptor"] == "other slot"
    assert row["original"]["slot"] == bay.ses_slot.element.slot


def test_label_of_the_user_replaces_the_name(service):
    svc = service("v140")
    controller, jbod = recorded_answer("v140")
    svc.middleware["enclosure.label.get_all"].return_value = {jbod["id"]: "rack 4"}
    assert [i["label"] for i in svc.query()] == [controller["name"], "rack 4"]


def test_jbofs_come_after_the_controller_in_the_order_of_their_ids(service):
    svc = service("v140")
    ignored = JBOF | {"id": "1", "should_ignore": True}
    svc.middleware["enclosure2.map_jbof"].return_value = [dict(JBOF), ignored]
    controller, jbod = recorded_answer("v140")
    jbof = {k: v for k, v in JBOF.items() if k != "should_ignore"} | {"label": JBOF["name"]}
    assert svc.query() == [controller, jbof, jbod]


def test_other_hardware_has_no_enclosures(service):
    svc = service("m50")
    svc.middleware["truenas.is_ix_hardware"].return_value = False
    assert svc.query() == []
    enclosure2.take_snapshot.assert_not_called()


def test_a_problem_is_logged_again_only_after_it_went_away(service, monkeypatch, caplog):
    svc = service("m50")
    good = enclosure2.resolve(enclosure2.take_snapshot())
    bad = replace(good, problems=("0:0:4:0: no answer",))
    monkeypatch.setattr(enclosure2, "resolve", Mock(side_effect=[good, bad, bad, good, bad]))
    for _ in range(5):
        svc.query()
    assert caplog.messages == ["enclosure: 0:0:4:0: no answer"] * 2


def test_an_unknown_shelf_is_logged(service, monkeypatch, caplog):
    svc = service("m50")
    system = enclosure2.resolve(enclosure2.take_snapshot())
    # An M50 has SES devices without bays, and they are not a problem.
    assert system.unused_devices
    shelf = replace(system.unused_devices[0], address="9:0:0:0", vendor="ACME", product="Shelf")
    system = replace(system, unused_devices=(*system.unused_devices, shelf))
    monkeypatch.setattr(enclosure2, "resolve", Mock(return_value=system))
    svc.query()
    assert caplog.messages == ["enclosure: 9:0:0:0: unknown enclosure ACME Shelf"]


@pytest.mark.parametrize("status,on", [("ON", True), ("OFF", False), ("CLEAR", False)])
def test_light_goes_to_the_bay(service, status, on):
    svc = service("v140")
    controller, _ = recorded_answer("v140")
    set_light(svc, controller["id"], 4, status)
    (bay,), options = enclosure2.set_identify.call_args
    assert bay.number == 4
    assert bay.drive == controller["elements"]["Array Device Slot"][4]["dev"]
    assert options == {"on": on}


def test_light_of_a_jbof_goes_to_the_jbof(service):
    svc = service("f60")
    svc.middleware["enclosure2.map_jbof"].return_value = [JBOF]
    set_light(svc, JBOF["id"], 3)
    svc.middleware["enclosure2.jbof_set_slot_status"].assert_called_once_with(JBOF["id"], 3, "ON")
    enclosure2.set_identify.assert_not_called()


@pytest.mark.parametrize("known,slot,message", [(False, 1, "not found"), (True, 99, "Slot 99 not found in enclosure")])
def test_light_of_something_that_does_not_exist(service, known, slot, message):
    svc = service("m50")
    with pytest.raises(ValidationError, match=message):
        set_light(svc, recorded_answer("m50")[0]["id"] if known else "nothing", slot)
    enclosure2.set_identify.assert_not_called()


def test_bay_without_a_light(service, monkeypatch):
    svc = service("m50")
    monkeypatch.setattr(enclosure2, "set_identify", set_identify)
    with pytest.raises(ValidationError, match="Slot 25 does not support identification"):
        set_light(svc, recorded_answer("m50")[0]["id"], 25)


@pytest.mark.parametrize("licensed", [True, False])
def test_refused_light_goes_to_the_other_controller(service, licensed):
    svc = service("f60")
    svc.middleware["failover.licensed"].return_value = licensed
    enclosure2.set_identify.side_effect = LightRefusedError("no")
    data = {"enclosure_id": "f60_nvme_enclosure", "slot": 2, "status": "ON"}
    svc.set_slot_status(data)
    remote = svc.middleware["failover.call_remote"]
    if licensed:
        remote.assert_called_once_with("enclosure2.set_slot_status", [data], {"raise_connect_error": False})
    else:
        remote.assert_not_called()


@pytest.mark.parametrize(
    "error,errname", [(FileNotFoundError(2, "gone"), "ENOENT"), (BmcTimeoutError("slow"), "EFAULT")]
)
def test_light_that_fails(service, error, errname):
    svc = service("f60")
    enclosure2.set_identify.side_effect = error
    with pytest.raises(CallError, match="Failed to change the light of slot 2") as e:
        set_light(svc, "f60_nvme_enclosure", 2)
    assert e.value.errname == errname
