from unittest.mock import Mock

import pytest
from truenas_pylibzfs import ZFSError

from middlewared.plugins.pool_ import dataset_query_utils as query

FILTERS = [["id", "=", "tank/data"]]


class FakeZFSException(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


@pytest.fixture
def callback(monkeypatch):
    cb = Mock()
    monkeypatch.setattr(query.truenas_pylibzfs, "ZFSException", FakeZFSException)
    monkeypatch.setattr(query, "generic_query_callback", cb)
    return cb


@pytest.fixture
def state():
    return query.QueryFiltersCallbackState(
        extra=query.ExtraArgs(retrieve_children=False), filters_compiled=query.compile_filters(FILTERS)
    )


def test_exact_lookup(callback, state):
    lzh = Mock()
    query._query_datasets(lzh, FILTERS, state)

    lzh.open_resource.assert_called_once_with(name="tank/data")
    callback.assert_called_once_with(lzh.open_resource.return_value, state)
    lzh.iter_root_filesystems.assert_not_called()
    assert not state.search_descendants


@pytest.mark.parametrize("code", [ZFSError.EZFS_NOENT, ZFSError.EZFS_INVALIDNAME])
def test_missing_or_invalid_dataset(callback, state, code):
    lzh = Mock()
    lzh.open_resource.side_effect = FakeZFSException(code)
    query._query_datasets(lzh, FILTERS, state)

    callback.assert_not_called()
    lzh.iter_root_filesystems.assert_not_called()


def test_open_error_falls_back_to_iteration(callback, state):
    lzh = Mock()
    lzh.open_resource.side_effect = FakeZFSException(ZFSError.EZFS_IO)
    query._query_datasets(lzh, FILTERS, state)

    assert state.search_descendants
    lzh.iter_root_filesystems.assert_called_once_with(callback=callback, state=state)


@pytest.mark.parametrize("error", [ValueError(), FakeZFSException(ZFSError.EZFS_NOENT)])
def test_callback_error_propagates(callback, state, error):
    lzh = Mock()
    callback.side_effect = error
    with pytest.raises(type(error)) as exc:
        query._query_datasets(lzh, FILTERS, state)

    assert exc.value is error
    lzh.iter_root_filesystems.assert_not_called()
