# JBOF (ES24N) tests

`jbof.create`, the shelf's RDMA link, its drives and enclosure, and `jbof.delete`, against the fake
ES24N (`middlewared/test/integration/fake_servers/es24n/`, see its README) running in a VM on the
system under test. Nothing is mocked between middleware and the shelf: real Redfish over HTTPS, a real
RDMA link (Soft-RoCE) and real NVMe-oF connections.

## Running

```sh
cd tests
./runtest.py --ip <IP> --password <PASSWORD> --interface <INTERFACE> --test_dir sharing_protocols/jbof
```

The system under test needs:

- a single node (the tests are marked `non_ha_test`);
- nested virtualization and the `rdma_rxe` module;
- internet access, to download the Ubuntu cloud image for the guest (as `tests/vm` does);
- room on the test pool for a 4 GiB sparse zvol.

A run takes about 2 minutes, most of it the image download and, after a shelf reset, waiting for the
host to notice that its connections to the shelf are gone.

## What the fixtures build

```
TrueNAS under test                                     shelf VM "es24n1"
  br240  192.0.2.1/24  ─────────────────────────────── mgmt0   192.0.2.11, 192.0.2.12 (Redfish, one per IOM)
  rxerp0 on vethrp0 ── vnetrp0 ── br241 ────────────── fabric0 (rxe, kernel nvmet), set up by jbof.create
```

- The bridges are created through the API. rxe can't sit on them, hence the veth pair; its bridge end
  is named `vnet…` so `interface.sync` leaves it alone.
- The guest disk is a clone of `<pool>/rdma-peer-image@pristine`: the Ubuntu cloud image with
  cloud-init disabled, from the `rdma_peer_image` fixture in `sharing_protocols/conftest.py`. The guest has no internet access; its files are copied in before it boots.
- `jbof.licensed` and `truenas.is_ix_hardware` are mocked: the system under test is not TrueNAS
  hardware.

Everything is removed at the end. If a run is interrupted, the next one removes its leftovers first.

## Layout

| | |
|---|---|
| `middlewared/test/integration/assets/rdma_peer_vm.py` | A Linux guest as an RDMA peer: image, bridges, rxe links, the VM. Not specific to JBOF. |
| `middlewared/test/integration/assets/es24n.py` | `es24n_shelves()`: one fake shelf per guest, each with its own identity. Designed for several shelves; the tests use one. |
| `test_jbof_es24n_vm.py` | The tests. |

## Debugging

From the system under test, `ssh -i /root/.ssh/rdma_peer_vm root@192.0.2.11` reaches the shelf's
guest. The fake runs there as `fake-es24n.service`; `journalctl -u fake-es24n` shows its log, and
`curl http://127.0.0.1:8080/state` shows the shelf as the fake sees it.
