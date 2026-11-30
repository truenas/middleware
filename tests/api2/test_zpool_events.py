from middlewared.test.integration.utils import call, client, pool
from middlewared.test.integration.utils.poll import poll


def test_send_change_event():
    pool_id = call("pool.query", [["name", "=", pool]], {"get": True})["id"]
    events = []

    with client() as c:
        c.subscribe("zpool.query", lambda mtype, **message: events.append((mtype, message)), sync=True)

        call("zpool.send_change_event", "nonexistent_pool_xyz")
        call("zpool.send_change_event", call("boot.pool_name"))
        call("zpool.send_change_event", pool)

        poll(lambda: events, timeout=30, message="zpool.query event was not received")

    assert [(mtype, message["id"]) for mtype, message in events] == [("CHANGED", pool_id)]
    fields = events[0][1]["fields"]
    assert fields["name"] == pool
    assert fields["topology"] is not None
    assert sorted(fields["properties"]) == [
        "autotrim",
        "class_normal_available",
        "class_normal_usable",
        "class_normal_used",
        "class_special_available",
        "class_special_usable",
        "class_special_used",
        "dedup_table_quota",
        "dedup_table_size",
    ]


def test_send_removed_event():
    events = []

    with client() as c:
        c.subscribe("zpool.query", lambda mtype, **message: events.append((mtype, message)), sync=True)

        call("zpool.send_removed_event", 12345)

        poll(lambda: events, timeout=30, message="zpool.query event was not received")

    assert [(mtype, message["id"]) for mtype, message in events] == [("REMOVED", 12345)]
