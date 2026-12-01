from __future__ import annotations

import asyncio
from collections import defaultdict
import functools
import json
from typing import TYPE_CHECKING, Any, Literal, NamedTuple, TypeAlias
from uuid import uuid4

from middlewared.api.base.handler.accept import validate_model
from middlewared.event import EventSource
from middlewared.service_exception import ValidationErrors

if TYPE_CHECKING:
    from middlewared.api.base import BaseModel
    from middlewared.api.base.server.ws_handler.rpc import RpcWebSocketApp
    from middlewared.main import Middleware


class IdentData(NamedTuple):
    subscriber: Subscriber
    name: str
    key: str


class Subscriber:
    def send_event(self, event_type: str, **kwargs: Any) -> None:
        raise NotImplementedError

    def terminate(self, error: Exception | None) -> None:
        raise NotImplementedError


class AppSubscriber(Subscriber):
    def __init__(self, app: RpcWebSocketApp, collection: str):
        self.app = app
        self.collection = collection

    def send_event(self, event_type: str, **kwargs: Any) -> None:
        self.app.send_event(self.collection, event_type, **kwargs)

    def terminate(self, error: Exception | None) -> None:
        self.app.notify_unsubscribed(self.collection, error)


class InternalSubscriber(Subscriber):
    def __init__(self) -> None:
        self.iterator = InternalSubscriberIterator()

    def send_event(self, event_type: str, **kwargs: Any) -> None:
        self.iterator.queue.put_nowait((False, (event_type, kwargs)))

    def terminate(self, error: Exception | None) -> None:
        if error:
            self.iterator.queue.put_nowait((True, error))
        else:
            self.iterator.queue.put_nowait(None)


_IteratorItem: TypeAlias = tuple[str, dict[str, Any]]
"""Event type and kwargs"""
_InternalIteratorItem: TypeAlias = tuple[Literal[True], Exception] | tuple[Literal[False], _IteratorItem] | None
"""Queue item type for InternalSubscriberIterator:
- (`True`, Exception): Error to be raised during iteration
- (`False`, _IteratorItem): Event data to be yielded to consumer
- `None`: End of iteration signal (StopAsyncIteration)"""


class InternalSubscriberIterator:
    def __init__(self) -> None:
        self.queue: asyncio.Queue[_InternalIteratorItem] = asyncio.Queue()

    def __aiter__(self) -> InternalSubscriberIterator:
        return self

    async def __anext__(self) -> _IteratorItem:
        item = await self.queue.get()

        if item is None:
            raise StopAsyncIteration

        is_error, value = item
        if is_error:
            raise value  # type: ignore[misc]
        else:
            return value  # type: ignore[return-value]


_EventSourceDict: TypeAlias = dict[str, EventSource[Any]]
"""Maps the JSON of the validated event source arguments to the active EventSource instance."""
_SubscriptionsDict: TypeAlias = defaultdict[str, set[str]]
"""Maps the JSON of the validated event source arguments to the idents subscribed to them."""


class EventSourceManager:
    def __init__(self, middleware: Middleware):
        self.middleware = middleware

        self.event_sources: dict[str, type[EventSource[Any]]] = {}
        self.instances: defaultdict[str, _EventSourceDict] = defaultdict(dict)
        self.idents: dict[str, IdentData] = {}
        self.subscriptions: defaultdict[str, _SubscriptionsDict] = defaultdict(lambda: defaultdict(set))

    def short_name_arg(self, name: str) -> tuple[str, str | None]:
        if ':' in name:
            shortname, arg = name.split(':', 1)
        else:
            shortname = name
            arg = None
        return shortname, arg

    def get_full_name(self, name: str, arg: str | None) -> str:
        if arg is None:
            return name
        else:
            return f'{name}:{arg}'

    def register(self, name: str, event_source: type[EventSource[Any]]) -> None:
        if not issubclass(event_source, EventSource):
            raise RuntimeError(f"{event_source} is not EventSource subclass")

        self.event_sources[name] = event_source

        self.middleware.role_manager.register_event(name, event_source.roles)

    async def subscribe(self, subscriber: Subscriber, ident: str, name: str, arg: str | None) -> None:
        if ident in self.idents:
            raise ValueError(f"Ident {ident} is already used")

        event_source = self.event_sources[name]
        try:
            typed_arg = self._parse_arg(event_source, arg)
        except ValidationErrors as e:
            subscriber.terminate(e)
            return

        key = typed_arg.model_dump_json()
        self.idents[ident] = IdentData(subscriber, name, key)
        self.subscriptions[name][key].add(ident)

        if (instance := self.instances[name].get(key)) is None:
            self.middleware.logger.trace("Creating new instance of event source %r:%r", name, key)
            instance = self.instances[name][key] = event_source(
                self.middleware, name, typed_arg,
                functools.partial(self._send_event, name, key),
                functools.partial(self._unsubscribe_all, name, key),
            )
            self.middleware.create_task(instance.process())
        else:
            self.middleware.logger.trace("Re-using existing instance of event source %r:%r", name, key)

        try:
            await instance.send_initial_state(subscriber)
        except Exception:
            self.middleware.logger.exception("EventSource %r:%r send_initial_state() failed", name, key)

    def _parse_arg(self, event_source: type[EventSource[Any]], arg: str | None) -> BaseModel:
        data = {}
        if arg is not None:
            try:
                data = json.loads(arg)
            except ValueError as e:
                verrors = ValidationErrors()
                verrors.add("", str(e))
                raise verrors

        return validate_model(event_source.args, data, dump_models=False)

    async def unsubscribe(self, ident: str, error: Exception | None = None) -> None:
        ident_data = self.idents.pop(ident, None)
        if ident_data is None:
            return

        self.terminate(ident_data, error)
        idents = self.subscriptions[ident_data.name][ident_data.key]
        idents.remove(ident)
        if not idents:
            self.middleware.logger.trace("Canceling instance of event source %r:%r as the last subscriber "
                                         "unsubscribed", ident_data.name, ident_data.key)
            instance = self.instances[ident_data.name].pop(ident_data.key)
            await instance.cancel()

    def terminate(self, ident: IdentData, error: Exception | None = None) -> None:
        ident.subscriber.terminate(error)

    async def subscribe_app(self, app: RpcWebSocketApp, ident: str, name: str, arg: str | None) -> None:
        await self.subscribe(AppSubscriber(app, self.get_full_name(name, arg)), ident, name, arg)

    async def unsubscribe_app(self, app: RpcWebSocketApp) -> None:
        for ident, ident_data in list(self.idents.items()):
            if isinstance(ident_data.subscriber, AppSubscriber) and ident_data.subscriber.app == app:
                await self.unsubscribe(ident)

    async def iterate(self, name: str, arg: str | None) -> InternalSubscriberIterator:
        ident = str(uuid4())
        subscriber = InternalSubscriber()
        await self.subscribe(subscriber, ident, name, arg)
        return subscriber.iterator

    def _send_event(self, name: str, key: str, event_type: str, **kwargs: Any) -> None:
        for ident in list(self.subscriptions[name][key]):
            try:
                ident_data = self.idents[ident]
            except KeyError:
                self.middleware.logger.trace("Ident %r is gone", ident)
                continue

            ident_data.subscriber.send_event(event_type, **kwargs)

    async def _unsubscribe_all(self, name: str, key: str, error: Exception | None = None) -> None:
        for ident in self.subscriptions[name][key]:
            self.terminate(self.idents.pop(ident), error)

        self.instances[name].pop(key, None)
        self.subscriptions[name][key].clear()
