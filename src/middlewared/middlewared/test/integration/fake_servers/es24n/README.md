# Fake ES24N

A software stand-in for the ES24N NVMe-oF expansion shelf (JBOF), so JBOF code can be tested without
one. It serves the Redfish API middleware uses, modelled on a recording of a real shelf. Standard
library only: the same code runs in unit tests, from a shell and inside a VM.

## Modules

| | |
|---|---|
| `model.py` | `Shelf`: the shelf's state (identity, credentials, IOMs, fabric ports, slots, power, cooling). Tests change the shelf here, never by editing JSON. |
| `redfish.py` | `RedfishService`: renders the Redfish resources from the model and handles requests. No networking, so it can be called directly. |
| `server.py` | `FakeES24N`: serves `RedfishService` over HTTPS, one listener per IOM. Also runs from a shell. |
| `guest.py` | Runs the fake inside a VM and keeps the guest in step with the model: fabric port addresses on the guest's NICs, one kernel NVMe-oF subsystem per drive. |
| `control.py` | A test control endpoint: change the shelf (reset, replace, drives, password) and read what middleware sent, when the model is in another process. |

## Two ways to run it

```
              model.Shelf ── redfish.RedfishService ── server.FakeES24N
                                                              │
                 ┌────────────────────────────────────────────┴───────────────┐
       in-process: unit tests                                  in a VM: integration tests
       127.0.0.1, free ports                                   guest.py, Soft-RoCE, kernel nvmet
       pytest/unit/plugins/jbof/                               tests/sharing_protocols/jbof/
```

**In-process** (unit tests, `pytest/unit/plugins/jbof/`). Middleware's Redfish client and
`truenas_pyenclosure` run against real HTTPS on 127.0.0.1. `truenas_pyenclosure` always uses port 443,
so its tests replace the function that connects. There is no data path: nothing to connect
drives to.

```python
with FakeES24N(Shelf(drives=4)) as fake:
    client = RedfishClient(fake.urls[0], "Admin", fake.shelf.password)
```

**In a VM** (integration tests, `tests/sharing_protocols/jbof/`). The shelf runs in a nested guest on
the TrueNAS under test, so `jbof.create`, the RDMA links and the NVMe-oF connections run for real.
`test/integration/assets/rdma_peer_vm.py` builds the guest and the links; `assets/es24n.py` starts
one shelf per guest. See `tests/sharing_protocols/jbof/README.md`.

**From a shell**, for poking at it by hand:

```sh
python3 -m middlewared.test.integration.fake_servers.es24n.server \
    --iom1 10.0.0.1:443 --iom2 10.0.0.2:443 --drives 4
```

## Changing the shelf during a test

In-process, call the model (`fake.shelf.reset()`, `fake.shelf.insert_drive(5)`). In a VM the model is
in the guest, so tests use the control endpoint, which `guest.py` serves on the guest's loopback.
`assets/es24n.py` wraps it: `shelf.reset()`, `shelf.replace()`, `shelf.state()`, `shelf.requests()`,
`shelf.control(method, path, data)`. A change the guest can't apply returns an error.

## Changing the fake

- Add state to the model, then render it in `redfish.py`; take names and fixed strings from the
  recording.
- Behaviour the recording could not show is implemented as a best guess and marked "not verified"
  in the code.
- `Shelf.unhandled` lists requests the fake could not answer. A non-empty list usually means
  middleware started using a resource the fake lacks.
- Cover changes with a unit test in `pytest/unit/plugins/jbof/`.

## Limits

- In a VM, a fabric port counts as cabled while its guest NIC has carrier; there is no way to unplug
  one yet.
- The VM fixtures don't support HA yet: on HA, `jbof.create` wires both controllers, and the standby
  has no data path to the shelf VM.
