from unittest.mock import Mock

import pytest

from middlewared.api.base import Field, model
from middlewared.api.base.fields import specs
from middlewared.api.base.server.event import event_source_models
from middlewared.event import EventSource


@model
class Args:
    pass


@model
class Entry:
    name: str = Field(description="Name.")


@model
class EntryEvent:
    result: Entry = Field(description="Entry.")


@model
class EntryWithIdEvent:
    id: str = Field(description="Entry ID.")
    result: Entry = Field(description="Entry.")


def field(model, name):
    return next(spec for spec in specs(model) if spec.name == name)


class DefaultEventSource(EventSource):
    args = Args
    event = EntryEvent


class CollectionEventSource(EventSource):
    args = Args
    event = EntryWithIdEvent
    event_types = ("ADDED", "CHANGED", "REMOVED")


class ChangedOnlyEventSource(EventSource):
    args = Args
    event = EntryEvent
    event_types = ("CHANGED",)


def test_default_event_source_documents_added_fields_only():
    models = event_source_models(DefaultEventSource)

    assert list(models) == ["Subscription parameters", "ADDED"]
    assert models["Subscription parameters"] is Args
    assert models["ADDED"].__name__ == "EntryEvent"
    assert [spec.name for spec in specs(models["ADDED"])] == ["fields"]
    assert field(models["ADDED"], "fields").type is Entry
    assert field(models["ADDED"], "fields").metadata["description"] == "Entry."


def test_collection_event_source_documents_each_event_type_with_id():
    models = event_source_models(CollectionEventSource)

    assert list(models) == ["Subscription parameters", "ADDED", "CHANGED", "REMOVED"]
    assert [models[t].__name__ for t in ("ADDED", "CHANGED", "REMOVED")] == [
        "EntryWithIdEvent",
        "EntryWithIdChangedEvent",
        "EntryWithIdRemovedEvent",
    ]
    assert [spec.name for spec in specs(models["ADDED"])] == ["id", "fields"]
    assert [spec.name for spec in specs(models["CHANGED"])] == ["id", "fields"]
    assert [spec.name for spec in specs(models["REMOVED"])] == ["id"]
    assert field(models["CHANGED"], "id").type is str
    assert field(models["CHANGED"], "id").metadata["description"] == "Entry ID."
    assert field(models["CHANGED"], "fields").type is Entry


def test_first_declared_event_type_keeps_bare_name():
    models = event_source_models(ChangedOnlyEventSource)

    assert list(models) == ["Subscription parameters", "CHANGED"]
    assert models["CHANGED"].__name__ == "EntryEvent"


def test_models_are_built_once():
    assert event_source_models(CollectionEventSource) is event_source_models(CollectionEventSource)


def make_source(event_source: type[EventSource]) -> tuple[EventSource, Mock]:
    send_event = Mock()
    return event_source(Mock(), "test.source", None, send_event, Mock()), send_event


@pytest.mark.parametrize(
    "event_source, event_type, kwargs",
    [
        (DefaultEventSource, "ADDED", {"fields": {}}),
        (CollectionEventSource, "ADDED", {"id": "a", "fields": {}}),
        (CollectionEventSource, "REMOVED", {"id": "a"}),
    ],
)
def test_send_event_passes_documented_frames(event_source, event_type, kwargs):
    source, send_event = make_source(event_source)

    source.send_event(event_type, **kwargs)

    send_event.assert_called_once_with(event_type, **kwargs)


@pytest.mark.parametrize(
    "event_source, event_type, kwargs",
    [
        (DefaultEventSource, "CHANGED", {"fields": {}}),
        (DefaultEventSource, "ADDED", {"id": "a", "fields": {}}),
        (CollectionEventSource, "CHANGED", {"fields": {}}),
        (CollectionEventSource, "REMOVED", {"id": "a", "fields": {}}),
    ],
)
def test_send_event_rejects_undocumented_frames(event_source, event_type, kwargs):
    source, send_event = make_source(event_source)

    with pytest.raises(AssertionError):
        source.send_event(event_type, **kwargs)

    send_event.assert_not_called()
