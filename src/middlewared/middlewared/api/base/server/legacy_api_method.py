from typing import TYPE_CHECKING, Any

from middlewared.api.base.handler.dump_params import dump_params
from middlewared.api.base.handler.frozen import downgrade_result, has_method, upgrade_params
from middlewared.api.base.server.method import Method
from middlewared.utils.service.call import MethodNotFoundError
from middlewared.utils.service.crud import real_crud_method

if TYPE_CHECKING:
    from middlewared.api.base.server.ws_handler.rpc import RpcWebSocketApp
    from middlewared.main import Middleware


class LegacyAPIMethod(Method):
    """
    A method as clients of an older API version see it. Converts the parameters to the current version and the result
    back.
    """

    def __init__(self, middleware: "Middleware", name: str, api_version: str):
        super().__init__(middleware, name)
        self.api_version = api_version
        methodobj = real_crud_method(self.methodobj) or self.methodobj
        self.current_accepts_model = getattr(methodobj, "new_style_accepts", None)
        self.current_returns_model = getattr(methodobj, "new_style_returns", None)

    @property
    def exists(self) -> bool:
        """Whether this version of the API has the method."""
        return has_method(self.api_version, self.name)

    def upgrade_params(self, params: list[Any]) -> list[Any]:
        return upgrade_params(self.api_version, self.name, params, self.current_accepts_model)  # type: ignore[arg-type]

    async def call(self, app: "RpcWebSocketApp", id_: Any, params: list[Any]) -> Any:
        if self.current_accepts_model:
            if not self.exists:
                raise MethodNotFoundError(*reversed(self.name.rsplit(".", 1)))
            params = self.upgrade_params(params)

        return await super().call(app, id_, params)

    async def _dump_result(self, app: "RpcWebSocketApp", methodobj: Any, result: Any) -> Any:
        # Secrets are redacted here, so the conversion never sees them.
        result = await super()._dump_result(app, methodobj, result)
        if self.current_returns_model:
            result = downgrade_result(self.api_version, self.name, result, self.current_returns_model)
        return result

    def dump_args(self, params: list[Any]) -> list[Any]:
        if self.current_accepts_model:  # FIXME: Remove this check when all models become new style
            return dump_params(self.current_accepts_model, params, False)

        return super().dump_args(params)
