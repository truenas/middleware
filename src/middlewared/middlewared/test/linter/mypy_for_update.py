"""mypy plugin: make every field optional when a ``ForUpdateMetaclass`` model is instantiated.

``ForUpdateMetaclass`` rewrites the default of every field to ``undefined`` after pydantic
builds the class, so ``FooUpdate(bar=1)`` is valid at runtime whatever ``FooEntry`` requires.
The pydantic mypy plugin derives ``__init__`` from the declared annotations alone and cannot
see what a metaclass does, so it still reports the inherited fields as missing arguments.

This plugin rewrites the constructor signature at each call site so that every keyword
argument is optional. Argument types stay checked.
"""

from __future__ import annotations

from typing import Callable

from mypy.nodes import ARG_NAMED, ARG_NAMED_OPT, TypeInfo
from mypy.plugin import FunctionSigContext, Plugin
from mypy.types import CallableType, FunctionLike, Overloaded

_METACLASS_FULLNAME = "middlewared.api.base.model.ForUpdateMetaclass"


def _is_for_update(info: TypeInfo) -> bool:
    metaclass = info.metaclass_type
    return metaclass is not None and metaclass.type.fullname == _METACLASS_FULLNAME


class _ForUpdatePlugin(Plugin):
    def get_function_signature_hook(self, fullname: str) -> Callable[[FunctionSigContext], FunctionLike] | None:
        sym = self.lookup_fully_qualified(fullname)
        if sym is None or not isinstance(sym.node, TypeInfo) or not _is_for_update(sym.node):
            return None
        return _make_fields_optional


def _make_fields_optional(ctx: FunctionSigContext) -> FunctionLike:
    signature = ctx.default_signature
    if isinstance(signature, CallableType):
        return _optional(signature)
    if isinstance(signature, Overloaded):
        return Overloaded([_optional(item) for item in signature.items])
    return signature


def _optional(signature: CallableType) -> CallableType:
    kinds = [ARG_NAMED_OPT if kind == ARG_NAMED else kind for kind in signature.arg_kinds]
    return signature.copy_modified(arg_kinds=kinds)


def plugin(version: str) -> type[Plugin]:
    return _ForUpdatePlugin
