"""mypy plugin: what the arguments of ``@model`` mean for the constructor.

mypy knows that models are dataclasses, but ``@model(update=True)`` makes every argument optional, and
``@model(omit=(...))`` removes the arguments of these fields. This plugin rewrites the constructor signature at each
call site accordingly. Argument types stay checked.
"""

from __future__ import annotations

import functools
from typing import Callable

from mypy.nodes import ARG_NAMED, ARG_NAMED_OPT, CallExpr, StrExpr, TupleExpr, TypeInfo
from mypy.plugin import ClassDefContext, FunctionSigContext, Plugin
from mypy.plugins.dataclasses import dataclass_tag_callback
from mypy.types import CallableType, FunctionLike, Overloaded

_MODEL = "middlewared.api.base.models.model"
_METADATA = "middlewared_model"


def _tag_model(ctx: ClassDefContext) -> None:
    args = dict(zip(ctx.reason.arg_names, ctx.reason.args)) if isinstance(ctx.reason, CallExpr) else {}
    omit = args.get("omit")
    ctx.cls.info.metadata[_METADATA] = {
        "update": "update" in args,
        "omit": [item.value for item in omit.items if isinstance(item, StrExpr)] if isinstance(omit, TupleExpr) else [],
    }
    dataclass_tag_callback(ctx)


class _ModelPlugin(Plugin):
    def get_class_decorator_hook(self, fullname: str) -> Callable[[ClassDefContext], None] | None:
        return _tag_model if fullname == _MODEL else None

    def get_function_signature_hook(self, fullname: str) -> Callable[[FunctionSigContext], FunctionLike] | None:
        sym = self.lookup_fully_qualified(fullname)
        if sym is None or not isinstance(sym.node, TypeInfo) or _METADATA not in sym.node.metadata:
            return None

        omit: set[str] = set()
        for info in reversed(sym.node.mro):
            # A model that declares a field again has it, whatever its parent omits
            omit = (omit - info.names.keys()) | set(info.metadata.get(_METADATA, {}).get("omit", ()))
        return functools.partial(_change_signature, sym.node.metadata[_METADATA]["update"], omit)


def _change_signature(update: bool, omit: set[str], ctx: FunctionSigContext) -> FunctionLike:
    signature = ctx.default_signature
    if isinstance(signature, CallableType):
        return _change(signature, update, omit)
    return Overloaded([_change(item, update, omit) for item in signature.items])


def _change(signature: CallableType, update: bool, omit: set[str]) -> CallableType:
    args = [
        (type_, ARG_NAMED_OPT if update and kind == ARG_NAMED else kind, name)
        for type_, kind, name in zip(signature.arg_types, signature.arg_kinds, signature.arg_names)
        if name not in omit
    ]
    return signature.copy_modified(
        arg_types=[arg[0] for arg in args], arg_kinds=[arg[1] for arg in args], arg_names=[arg[2] for arg in args]
    )


def plugin(version: str) -> type[Plugin]:
    return _ModelPlugin
