import functools
from typing import Any, Iterator, NamedTuple, get_args, get_origin

from middlewared.api.base.fields import Mark, alternatives, is_model, specs
from middlewared.utils.lang import undefined

__all__ = ["FullAdminField", "full_admin_fields", "full_admin_payload_fields"]


class FullAdminField(NamedTuple):
    """A `FullAdmin` field found inside a method's payload.

    :ivar path: the field's location within the payload, as the sequence of keys leading to it.
    :ivar default: the comparison baseline when the payload being checked has no stored counterpart (i.e. on
        create). This is the field's default, except for a model of an update, where every default is `undefined`;
        nothing that a caller sends is equal to it, so such a field fails closed.
    """

    path: tuple[str, ...]
    default: Any


@functools.cache
def full_admin_fields(model: Any) -> tuple[FullAdminField, ...]:
    """Every `FullAdmin` field of `model`, including those of the models it nests.

    :param model: any API model.
    :return: the fields, each with the sequence of keys leading to it from `model`.
    """
    return tuple(_walk(model, ()))


@functools.cache
def full_admin_payload_fields(accepts: Any) -> tuple[str, tuple[FullAdminField, ...]]:
    """The `FullAdmin` fields of the payload that `accepts` wraps.

    The payload of a CRUD or config method is the first parameter that declares `FullAdmin` fields: the id before
    it is a scalar, and the options after it carry none. The name of that parameter is returned alongside the
    fields: it is the prefix `accept_params` puts on validation errors for the same payload (`smb_update`,
    `rsync_task_create`, `data`, ...), so errors raised against these fields read the same way as any other
    validation error on the endpoint.

    Methods that spread `FullAdmin` fields over several parameters have to name their models themselves; see
    `full_admin_fields`.

    :param accepts: the `new_style_accepts` model of a method.
    :return: the payload parameter's name, and its `FullAdmin` fields. Both are empty if there are none.
    """
    for spec in specs(accepts):
        if fields := tuple(_walk(spec.type, ())):
            return spec.key, fields

    return "", ()


def _walk(type_: Any, path: tuple[str, ...], seen: tuple[Any, ...] = (), aliased: str = "") -> Iterator[FullAdminField]:
    """Every `FullAdmin` field that `type_` leads to.

    :param path: the keys that lead to `type_`.
    :param seen: models on this path. They may refer to each other, and are only followed once.
    :param aliased: a field on this path that has an alias. Enforcement addresses a field by one key, and a caller
        may send the name or the alias, so a marked field must not be reached through one.
    """
    for member, _ in alternatives(type_):
        if is_model(member) and member not in seen:
            for spec in specs(member):
                where = (*path, spec.key)
                alias = aliased or (f"{member.__name__}.{spec.name}" if spec.key != spec.name else "")
                if Mark.FULL_ADMIN in spec.marks:
                    if alias:
                        raise TypeError(
                            f"{'.'.join(where)} is a `FullAdmin` field reached through aliased field {alias}. Please "
                            "drop the alias or rename the field."
                        )
                    yield FullAdminField(where, spec.default() if spec.default else undefined)
                else:
                    yield from _walk(spec.type, where, (*seen, member), alias)
        elif get_origin(member) in (list, set, tuple, dict):
            if any(next(_walk(item, path, seen), None) for item in get_args(member)):
                raise TypeError(
                    f"{'.'.join(path)} is a collection whose items declare `FullAdmin` field(s). This is not "
                    f"supported: such a field is addressed by the sequence of keys leading to it, which cannot name a "
                    f"collection item. Please, mark the collection itself instead."
                )
