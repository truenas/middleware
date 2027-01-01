import dataclasses
import functools
from typing import TYPE_CHECKING, Any, get_type_hints

from middlewared.api.base.models import EVENT_MODEL_SUFFIXES, event_model

if TYPE_CHECKING:
    from middlewared.event import EventSource
    from middlewared.main import Middleware


@functools.cache
def event_source_models(event_source: type["EventSource[Any]"]) -> dict[str, type[Any] | None]:
    """
    Models that document an event source: its subscription parameters and each event type it sends.

    `event_source.event` declares the payload as its `result` field, which is sent as the event's `fields`, and,
    if the source sends one, the `id` field.

    The first declared event type keeps the bare `event_source.event` name, so the type names generated from earlier
    dumps do not change. The others are named the way CRUD service events are (`...ChangedEvent`, `...RemovedEvent`).

    The result is cached: it does not depend on the API version. Do not mutate it.
    """
    assert event_source.event is not None
    hints = get_type_hints(event_source.event, include_extras=True)
    fields = {field.name: (hints[field.name], field) for field in dataclasses.fields(event_source.event)}
    base_name = event_source.event.__name__.removesuffix("Event")

    models: dict[str, type[Any] | None] = {"Subscription parameters": event_source.args}
    for i, event_type in enumerate(event_source.event_types):
        models[event_type] = event_model(
            event_source.event.__name__ if i == 0 else base_name + EVENT_MODEL_SUFFIXES[event_type],
            event_source.__module__,
            event_type,
            id_=fields.get("id"),
            fields=fields["result"],
        )

    return models


class Event:
    """
    Represents a middleware API event used in JSON-RPC server.
    """

    def __init__(self, middleware: "Middleware", name: str, event: dict[str, Any]):
        """
        :param middleware: `Middleware` instance
        :param name: event name
        :param event: event description
        """
        self.middleware = middleware
        self.name = name
        self.event = event
