"""Birth time of files that NFS clients create and touch (NAS-146123).

For an exclusive create nfsd keeps the client's verifier, eight opaque bytes,
in the mtime and atime of the new file until the client sets them. ZFS lowers
the birth time to an older mtime, but only when a local program sets it. If it
did so for nfsd, the birth time would become whatever date the verifier looks
like, and nothing would correct it later.

``tests/unit/test_zfs_setattr.py`` covers the local side of that rule.
"""

import struct

import nfs4lib
import nfs_ops
import pytest
from xdrdef.nfs3_const import EXCLUSIVE, NFS3_OK, NFSPROC3_CREATE
from xdrdef.nfs3_type import createhow3, diropargs3
from xdrdef.nfs4_const import (
    CLAIM_NULL,
    EXCLUSIVE4_1,
    FATTR4_MODE,
    FATTR4_TIME_MODIFY_SET,
    NFS4_OK,
    OPEN4_CREATE,
    OPEN4_SHARE_ACCESS_BOTH,
    OPEN4_SHARE_ACCESS_WANT_NO_DELEG,
    OPEN4_SHARE_DENY_NONE,
    SET_TO_CLIENT_TIME4,
)
from xdrdef.nfs4_type import (
    createhow4,
    creatverfattr,
    nfstime4,
    open_claim4,
    open_owner4,
    openflag4,
    settime4,
    stateid4,
)

from middlewared.test.integration.utils import call
from middlewared.test.integration.utils.client import truenas_server
from protocols import nfs_share
from protocols.pynfs_proto import PynfsClient, PynfsClient3

op = nfs_ops.NFS4ops()
op3 = nfs_ops.NFS3ops()

NFS_SHARE_OPTS = {"mapall_user": "root", "mapall_group": "root"}

# Linux clients send their jiffies and a PID. nfsd reads both in the byte order
# of the server and stores them as the seconds of the mtime and the atime.
VERIFIER_MTIME = 28316840  # 1970-11-24
VERIFIER = struct.pack("<II", VERIFIER_MTIME, 4321)

OLD_MTIME = 1000000000  # 2001-09-09


def exclusive_create_v3(n, name):
    parent_fh, leaf = n._split_parent_name(name)
    how = createhow3(EXCLUSIVE, verf=VERIFIER)
    res = n._c.proc(NFSPROC3_CREATE, op3.create(diropargs3(parent_fh, leaf), how))
    assert res.status == NFS3_OK, f"exclusive create failed: status={res.status}"


def exclusive_create_v4(n, name):
    """OPEN with EXCLUSIVE4_1, as Linux clients do for O_EXCL since NFSv4.1."""
    parent, leaf = n._split_parent_name(name)
    how = createhow4(EXCLUSIVE4_1, ch_createboth=creatverfattr(VERIFIER, {FATTR4_MODE: 0o644}))
    res = n._sess.compound(
        nfs4lib.use_obj(parent)
        + [
            op.open(
                0,
                OPEN4_SHARE_ACCESS_BOTH | OPEN4_SHARE_ACCESS_WANT_NO_DELEG,
                OPEN4_SHARE_DENY_NONE,
                open_owner4(n._clt.clientid, b"birth-time-owner"),
                openflag4(OPEN4_CREATE, how),
                open_claim4(CLAIM_NULL, leaf),
            )
        ]
    )
    assert res.status == NFS4_OK, f"exclusive create failed: status={res.status}"
    # A leaked open would keep the dataset busy at teardown.
    n._close_stateid(n._full_components(name), res.resarray[-1].stateid, label="exclusive create")


@pytest.mark.parametrize(
    "client,exclusive_create",
    [
        pytest.param(PynfsClient3, exclusive_create_v3, id="nfs3"),
        pytest.param(PynfsClient, exclusive_create_v4, id="nfs4"),
    ],
)
def test_exclusive_create_keeps_birth_time(start_nfs, nfs_dataset, client, exclusive_create):
    """The verifier of an exclusive create must not end up in the birth time."""
    with nfs_dataset("nfs_btime_exclusive") as ds:
        path = f"/mnt/{ds}"
        with nfs_share(path, NFS_SHARE_OPTS), client(truenas_server.ip, path) as n:
            exclusive_create(n, "file")
            st = call("filesystem.stat", f"{path}/file")

    # If nfsd ever keeps the verifier elsewhere, this test proves nothing.
    assert st["mtime"] == VERIFIER_MTIME, st
    # The server sets the ctime here, so it tells when the file was really made.
    assert abs(st["ctime"] - st["btime"]) < 60, st


def test_client_mtime_keeps_birth_time(start_nfs, nfs_dataset):
    """An older mtime from a client, as ``cp -p`` sends, leaves the birth time alone."""
    with nfs_dataset("nfs_btime_setattr") as ds:
        path = f"/mnt/{ds}"
        with nfs_share(path, NFS_SHARE_OPTS), PynfsClient(truenas_server.ip, path) as n:
            n.create("file")
            before = call("filesystem.stat", f"{path}/file")
            mtime = settime4(SET_TO_CLIENT_TIME4, nfstime4(OLD_MTIME, 0))
            res = n._sess.compound(
                nfs4lib.use_obj(n._full_components("file"))
                + [op.setattr(stateid4(0, b"\0" * 12), {FATTR4_TIME_MODIFY_SET: mtime})]
            )
            assert res.status == NFS4_OK, f"setting the mtime failed: status={res.status}"
            after = call("filesystem.stat", f"{path}/file")

    assert after["mtime"] == OLD_MTIME, after
    assert after["btime"] == before["btime"], after
