from __future__ import annotations

from datetime import datetime
from functools import partial
from operator import itemgetter
from typing import TYPE_CHECKING, Any, Iterable, Literal, Mapping, Required, Sequence, TypedDict, TypeVar, overload

import truenas_pyfilter as _tf
from truenas_pyfilter import CompiledFilters, CompiledOptions, match  # noqa: F401 (re-exported)

from middlewared.api.base import dump, query_result_item, validate
from middlewared.api.base.validation import unchecked_object
from middlewared.api.base.validators.filters import TIMESTAMP_DESIGNATOR
from middlewared.service_exception import MatchNotFound

if TYPE_CHECKING:
    from middlewared.api.current import QueryOptions

    _Entry = TypeVar('_Entry', bound=Mapping[str, Any] | type[Any])
else:
    _Entry = TypeVar('_Entry')

CF_EMPTY: CompiledFilters = _tf.compile_filters([])
CO_EMPTY: CompiledOptions = _tf.compile_options()


_OBJECT = object()
"""Key of the object in the dict that stands for it while filtering."""
_TIMESTAMP_OPS = frozenset(('=', '!=', '<', '>', '<=', '>='))


def _preprocess_date_filters(filters: Sequence[Any], depth: int = 0) -> list[Sequence[Any]] | None:
    """
    Walk a filter tree for .$date operands; return a rebuilt tree with suffixes stripped
    and ISO strings replaced with datetime objects, or None if no .$date was found.

    e.g. ["expires.$date", ">", "2024-01-01T00:00:00"] ->
         ["expires", ">", datetime(2024, 1, 1)]
    """
    if depth > 3:
        raise ValueError('query-filters max recursion depth exceeded')

    result: list[Sequence[object]] = []
    changed = False
    for f in filters:
        if len(f) == 2 and isinstance(f[0], str) and f[0] == 'OR':
            # OR node: ['OR', [branch, ...]]
            sub = _preprocess_date_filters(f[1], depth + 1)
            result.append([f[0], sub if sub is not None else list(f[1])])
            if sub is not None:
                changed = True
        elif f and isinstance(f[0], list):
            # AND group inside OR: [[filter, ...], ...]
            sub = _preprocess_date_filters(f, depth + 1)
            result.append(sub if sub is not None else list(f))
            if sub is not None:
                changed = True
        else:
            field, op, value = f
            if isinstance(field, str) and field.endswith(TIMESTAMP_DESIGNATOR):
                if op not in _TIMESTAMP_OPS:
                    raise ValueError(f'{op}: invalid timestamp operation.')
                if not isinstance(value, str):
                    raise ValueError(
                        f'{value}: must be an ISO-8601 formatted timestamp string'
                    )
                field = field[:-len(TIMESTAMP_DESIGNATOR)]
                try:
                    value = datetime.fromisoformat(value)
                except ValueError:
                    raise ValueError(
                        f'{value}: must be an ISO-8601 formatted timestamp string'
                    ) from None
                changed = True
            result.append([field, op, value])
    return result if changed else None


class _FilterListBaseOptions(TypedDict, total=False):
    select: list[str | list[str]]
    order_by: list[str]
    offset: int
    limit: int
    force_sql_filters: bool
    relationships: bool
    extend: str | None
    extend_context: str | None
    prefix: str | None
    extra: dict[str, Any]


class _FilterListGetOptions(_FilterListBaseOptions, total=False):
    get: Required[Literal[True]]
    count: Literal[False]


class _FilterListCountOptions(_FilterListBaseOptions, total=False):
    count: Required[Literal[True]]
    get: Literal[False]


@overload
def filter_list(
    _list: Iterable[_Entry],
    filters: Sequence[Sequence[Any]] | None,
    options: _FilterListCountOptions,
) -> int: ...


@overload
def filter_list(
    _list: Iterable[_Entry],
    filters: Sequence[Sequence[Any]] | None,
    options: _FilterListGetOptions,
) -> _Entry: ...


@overload
def filter_list(
    _list: Iterable[_Entry],
    filters: Sequence[Sequence[Any]] | None = None,
    options: None = None,
) -> list[_Entry]: ...


@overload
def filter_list(
    _list: Iterable[_Entry],
    filters: Sequence[Sequence[Any]] | None = None,
    options: dict[str, Any] | None = None,
) -> list[_Entry] | _Entry | int: ...


@overload
def filter_list[E](
    _list: Iterable[E],
    filters: Sequence[Sequence[Any]],
    options: QueryOptions,
    model: type[Any],
) -> list[E] | E | int: ...


def filter_list(
    _list: Iterable[Any],
    filters: Sequence[Sequence[Any]] | None = None,
    options: dict[str, Any] | _FilterListGetOptions | _FilterListCountOptions | QueryOptions | None = None,
    model: type[Any] | None = None,
) -> Any:
    """
    Main entry point for filtering, selecting, ordering and paginating data collections.

    :param model: the API model of the items, when they are objects and not dicts.
    """
    if model is not None:
        return _filter_objects(_list, filters, options, model)

    cf = compile_filters(list(filters or []))
    co = compile_options(options or {})
    rv = _tf.tnfilter(_list, filters=cf, options=co)
    if isinstance(rv, int):
        return rv   # count=True: tnfilter returns int directly
    if co.get:
        try:
            return rv[0]
        except IndexError:
            raise MatchNotFound() from None
    return rv


def _filter_objects(objects: Iterable[Any], filters: Any, options: Any, model: type[Any]) -> Any:
    """Fields have their names in the API. An item misses the fields that `options` does not select."""
    rows = ({**dump(item, secrets=True), _OBJECT: item} for item in objects)
    result = filter_list(rows, filters, options)
    if isinstance(result, int):
        return result

    select = (options.get('select') if isinstance(options, dict) else options.select) if options else None
    to_object = partial(unchecked_object, query_result_item(model)) if select else itemgetter(_OBJECT)
    return to_object(result) if isinstance(result, dict) else [to_object(row) for row in result]


def compile_filters(filters: list[Sequence[Any]]) -> CompiledFilters:
    """
    Validate and pre-compile a filter list for reuse. Handles .$date preprocessing.
    Store the returned object at module or class level to avoid recompiling on every call.
    """
    if not filters:
        return CF_EMPTY

    if (preprocessed := _preprocess_date_filters(filters)) is not None:
        filters = preprocessed

    return _tf.compile_filters(filters)


def compile_options(
    options: dict[str, Any] | _FilterListGetOptions | _FilterListCountOptions | QueryOptions | None = None,
) -> _tf.CompiledOptions:
    """
    Pre-compile query options for reuse. Validation is performed by the C layer.
    Store the returned object at module or class level to avoid recompiling on every call.
    """
    from middlewared.api.current import QueryOptions

    if options is None:
        return CO_EMPTY

    if isinstance(options, dict):
        # Eventually, get rid of this branch
        options_inst: QueryOptions = validate(QueryOptions, {
            k: v for k, v in options.items() if k not in {"extend", "extend_context", "extend_fk", "prefix"}
        })
    else:
        options_inst = options

    return _tf.compile_options(
        get=options_inst.get,
        count=options_inst.count,
        select=options_inst.select,
        order_by=options_inst.order_by,
        offset=options_inst.offset,
        limit=options_inst.limit,
    )


def filter_getattrs_and_ops(filters: Sequence[Any]) -> tuple[set[str], set[str]]:
    """
    Get the attributes a filter list reads and the operators it applies to them.

    A group of filters nested in an `OR` reports the operator `AND`.
    """
    attrs: set[str] = set()
    ops: set[str] = set()
    for f in filters:
        if not isinstance(f, (list, tuple)):
            raise ValueError('Invalid filter.')

        if len(f) == 2 and f[0] == 'OR':
            if not isinstance(f[1], (list, tuple)) or not f[1]:
                raise ValueError('Invalid filter.')
            nested_attrs, nested_ops = filter_getattrs_and_ops(f[1])
        elif f and isinstance(f[0], (list, tuple)):
            nested_attrs, nested_ops = filter_getattrs_and_ops(f)
            nested_ops.add('AND')
        elif len(f) == 3:
            attrs.add(f[0])
            ops.add(f[1])
            continue
        else:
            raise ValueError('Invalid filter.')

        attrs |= nested_attrs
        ops |= nested_ops

    return attrs, ops


def filter_getattrs(filters: Sequence[Any]) -> set[str]:
    """
    Get a set of attributes in a filter list.
    """
    return filter_getattrs_and_ops(filters)[0]


def _filter_fields(filters: Sequence[Any]) -> Iterable[str]:
    for f in filters:
        if len(f) == 2 and f[0] == 'OR':
            yield from _filter_fields(f[1])
        elif f and isinstance(f[0], (list, tuple)):
            # AND group inside OR
            yield from _filter_fields(f)
        else:
            yield f[0].split('.', 1)[0]


def select_with_query_fields(filters: Sequence[Any], options: Mapping[str, Any]) -> list[str | list[str]]:
    """
    `options['select']` plus the top-level fields that `filters` read, for an extend context that skips computing
    unselected fields. Filters run before `select` is applied, so those fields must still be computed. Empty when
    `select` is, meaning every field.
    """
    if not (select := options.get('select')):
        return []

    return [*select, *_filter_fields(filters)]
