"""mypy plugin: reject ``call("ns.method")`` / ``call_sync("ns.method")`` when ``ns.method``
is reachable through ``Middleware.services``. Such methods must be called with ``call2`` /
``call_sync2`` so that mypy checks their arguments and result.
"""

from typing import Callable

from mypy.errorcodes import ErrorCode
from mypy.nodes import (
    AssignmentStmt,
    CallExpr,
    Decorator,
    FuncDef,
    MemberExpr,
    OverloadedFuncDef,
    RefExpr,
    StrExpr,
    TypeInfo,
    Var,
)
from mypy.plugin import MethodContext, Plugin
from mypy.types import Instance, Type, get_proper_type


class _LegacyCallPlugin(Plugin):
    def get_method_hook(self, fullname: str) -> Callable[[MethodContext], Type] | None:
        if fullname in ("middlewared.main.Middleware.call", "middlewared.main.Middleware.call_sync"):
            return self._check
        return None

    def _check(self, ctx: MethodContext) -> Type:
        if not ctx.args or not ctx.args[0] or not isinstance(ctx.args[0][0], StrExpr):
            return ctx.default_return_type

        method_name = ctx.args[0][0].value
        if (
            isinstance(ctx.context, CallExpr)
            and isinstance(ctx.context.callee, MemberExpr)
            and self._resolve(method_name)
        ):
            call_name = ctx.context.callee.name
            ctx.api.fail(
                f'"{method_name}" belongs to a converted service: use {call_name}2(self.s.{method_name}, ...)',
                ctx.context,
                code=ErrorCode("legacy-call", "Use call2 for methods of converted services", "General"),
            )

        return ctx.default_return_type

    def _resolve(self, method_name: str) -> bool:
        sym = self.lookup_fully_qualified("middlewared.main.ServiceContainer")
        if sym is None or not isinstance(sym.node, TypeInfo):
            return False

        info = sym.node
        *namespace, method = method_name.split(".")
        if not namespace:
            return False

        for part in namespace:
            attribute_class = _attribute_class(info, part)
            if attribute_class is None:
                return False

            info = attribute_class

        node = info.get(method)
        return node is not None and isinstance(node.node, (FuncDef, OverloadedFuncDef, Decorator))


def _attribute_class(info: TypeInfo, name: str) -> TypeInfo | None:
    attr = info.get(name)
    if attr is None or not isinstance(attr.node, Var):
        return None

    attr_type = get_proper_type(attr.node.type)
    if isinstance(attr_type, Instance):
        return attr_type.type

    # Within the import cycle of `middlewared.main`, the hook can run before mypy infers
    # `self.<name> = Service(middleware)`. Semantic analysis is complete, so read the assignment.
    init = info.get("__init__")
    if init is None or not isinstance(init.node, FuncDef):
        return None

    for stmt in init.node.body.body:
        if (
            isinstance(stmt, AssignmentStmt)
            and isinstance(stmt.lvalues[0], MemberExpr)
            and stmt.lvalues[0].name == name
            and isinstance(stmt.rvalue, CallExpr)
            and isinstance(stmt.rvalue.callee, RefExpr)
            and isinstance(stmt.rvalue.callee.node, TypeInfo)
        ):
            return stmt.rvalue.callee.node

    return None


def plugin(version: str) -> type[Plugin]:
    return _LegacyCallPlugin
