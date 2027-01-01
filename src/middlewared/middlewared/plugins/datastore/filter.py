import operator
from typing import Any, Iterable, Literal

from sqlalchemy import Column, ForeignKey, Table, case, func

from middlewared.api.base.server.encoder import encode
from middlewared.utils.jsonpath import JSON_PATH_PREFIX, json_path_parse

from .schema import SchemaMixin


def in_(col: Column, value: Iterable):
    has_nulls = None in value
    value = [v for v in value if v is not None]
    expr = col.in_(value)
    if has_nulls:
        expr = expr | (col == None)  # noqa
    return expr


def nin(col: Column, value: Iterable):
    has_nulls = None in value
    value = [v for v in value if v is not None]
    expr = ~col.in_(value)
    if has_nulls:
        expr = expr & (col != None)  # noqa
    return expr


def json_extract_operand(value: Any) -> Any:
    if isinstance(value, (list, dict)):
        return encode(value, separators=(',', ':'), sort_keys=True)
    return value


FiltersList = Iterable[list | tuple[str, str, Any] | tuple[Literal['OR'], 'FiltersList']]


class FilterMixin(SchemaMixin):
    def _filters_contains_foreign_key(self, filters: FiltersList) -> bool:
        for f in filters:
            if not isinstance(f, (list, tuple)):
                raise ValueError('Filter must be a list or tuple: {0}'.format(f))
            if len(f) == 3:
                name, _, _ = f
                if any((x in name for x in ['__', '.'])):
                    return True
        return False

    def _filters_to_queryset(
        self,
        filters: FiltersList,
        table: Table,
        prefix: str | None,
        aliases: dict[ForeignKey, Table],
        guard_malformed_json: bool = False
    ) -> list:
        opmap = {
            '=': operator.eq,
            '!=': operator.ne,
            '>': operator.gt,
            '>=': operator.ge,
            '<': operator.lt,
            '<=': operator.le,
            '~': lambda col, value: col.op('regexp')(value),
            'in': in_,
            'nin': nin,
            '^': lambda col, value: col.startswith(value),
            '$': lambda col, value: col.endswith(value),
            'rin': lambda col, value: col.contains(value),
        }

        rv = []
        for f in filters:
            if not isinstance(f, (list, tuple)):
                raise ValueError('Filter must be a list or tuple: {0}'.format(f))
            if len(f) == 3:
                name, op, value = f
                is_json_extract = False

                # Special handling for JSONPath, e.g. "$.foo.bar" for sqlalchemy JSON data type
                # Sample filter: [['$.service_data.origin', '=', '192.168.1.200']]
                #
                # WARNING: this capability doesn't exist for encrypted JSON fields.
                if name.startswith(JSON_PATH_PREFIX):
                    name, json_target = json_path_parse(name)
                    raw_col = self._get_col(table, name, prefix)
                    # Set up JSON1 operation to extract JSON data for filtering
                    col = func.json_extract(raw_col, json_target)
                    is_json_extract = True
                elif matched := next((x for x in ['__', '.'] if x in name), False):
                    fk, name = name.split(matched, 1)
                    col = self._get_col(aliases[list(self._get_col(table, fk, prefix).foreign_keys)[0]], name, '')
                else:
                    col = self._get_col(table, name, prefix)

                if op not in opmap:
                    raise ValueError('Invalid operation: {0}'.format(op))

                # json_extract returns arrays and objects as JSON strings. Serialize list and dict operands so they
                # compare equal. Sample filter: [['$.event_data.params', '=', [1]]]
                if is_json_extract:
                    if op in ('in', 'nin') and isinstance(value, list):
                        value = [json_extract_operand(v) for v in value]
                    else:
                        value = json_extract_operand(value)

                q = opmap[op](col, value)
                if is_json_extract and guard_malformed_json:
                    # json_extract() raises "malformed JSON" if the column holds non-JSON text,
                    # which aborts the entire statement. CASE guarantees json_valid() is evaluated
                    # before json_extract(), so a row with non-JSON data is skipped instead.
                    q = case((func.json_valid(raw_col), q), else_=False)
                rv.append(q)
            elif len(f) == 2:
                op, value = f
                if op == 'OR':
                    or_value = None
                    for value in self._filters_to_queryset(value, table, prefix, aliases, guard_malformed_json):
                        if or_value is None:
                            or_value = value
                        else:
                            or_value |= value
                    rv.append(or_value)
                else:
                    raise ValueError('Invalid operation: {0}'.format(op))
            else:
                raise ValueError('Invalid filter {0}'.format(f))
        return rv
