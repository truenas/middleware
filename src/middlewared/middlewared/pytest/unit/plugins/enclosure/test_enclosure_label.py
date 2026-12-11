"""``enclosure.label.move``: an enclosure whose id changes keeps its label."""

from unittest.mock import Mock

import pytest

from middlewared.plugins.enclosure_.enclosure_label import EnclosureLabelService
from middlewared.pytest.unit.middleware import Middleware
from middlewared.utils.filter_list import filter_list


class Labels:
    """``EnclosureLabelService`` over an in-memory ``enclosure.label`` table."""

    def __init__(self, **labels):
        self.rows = []
        self.middleware = Middleware()
        self.middleware["datastore.query"] = Mock(side_effect=self._query)
        self.middleware["datastore.delete"] = Mock(side_effect=self._delete)
        self.middleware["datastore.insert"] = Mock(side_effect=self._insert)
        self.middleware["datastore.update"] = Mock(side_effect=self._update)
        self.service = EnclosureLabelService(self.middleware)
        for encid, label in labels.items():
            self._insert("enclosure.label", {"encid": encid, "label": label})

    def _query(self, datastore, filters=None):
        assert datastore == "enclosure.label"
        return [dict(row) for row in filter_list(self.rows, filters or [])]

    def _delete(self, datastore, filters):
        assert datastore == "enclosure.label"
        doomed = filter_list(self.rows, filters)
        self.rows = [row for row in self.rows if row not in doomed]

    def _insert(self, datastore, data):
        assert datastore == "enclosure.label"
        # encid is unique in the real table.
        assert data["encid"] not in {row["encid"] for row in self.rows}
        self.rows.append({"id": max((row["id"] for row in self.rows), default=0) + 1, **data})

    def _update(self, datastore, id_, data):
        assert datastore == "enclosure.label"
        [row] = [row for row in self.rows if row["id"] == id_]
        # encid is unique in the real table.
        assert data.get("encid") not in {other["encid"] for other in self.rows if other is not row}
        row.update(data)

    async def all(self):
        return await self.service.get_all()


@pytest.mark.asyncio
async def test_move():
    labels = Labels(old="rack 4, top", other="head unit")
    [row] = [row for row in labels.rows if row["encid"] == "old"]
    await labels.service.move("old", "new")
    # The same row is re-keyed.
    assert row["encid"] == "new"
    # The label moves, and other enclosures' labels are left alone.
    assert await labels.all() == {"new": "rack 4, top", "other": "head unit"}


@pytest.mark.asyncio
async def test_move_replaces_a_label_left_under_the_new_id():
    # encid is unique, so a stale label under the new id has to go first.
    labels = Labels(old="rack 4, top", new="stale")
    await labels.service.move("old", "new")
    assert await labels.all() == {"new": "rack 4, top"}


@pytest.mark.asyncio
async def test_move_without_a_label():
    # The enclosure had no label, so nothing is moved, and a label under the new id is left alone.
    labels = Labels(new="set before", other="head unit")
    await labels.service.move("old", "new")
    assert await labels.all() == {"new": "set before", "other": "head unit"}
