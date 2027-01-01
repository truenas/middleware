import logging
from typing import Any

from middlewared.api.base.models import dump
from middlewared.api.base.validation import validate
from middlewared.service_exception import ValidationErrors

from .redact import redact

logger = logging.getLogger(__name__)

__all__ = ["serialize_result"]


def serialize_result(model: Any, result: Any, expose_secrets: bool, allow_fallback: bool) -> Any:
    """
    Serializes a `result` of the method execution using the corresponding `model`.

    :param model: model of the method return value.
    :param result: method return value.
    :param expose_secrets: if false, will replace `Secret` parameters with a placeholder.
    :param allow_fallback: if false, a serialization error will raise an exception.
    :return: serialized method execution result.
    """
    try:
        return dump(validate(model, {"result": result}), secrets=expose_secrets)["result"]
    except ValidationErrors as e:
        if not allow_fallback:
            raise

        logger.warning(f"Serialization error when serializing {model}: {e}. Falling back to `redact`")
        return result if expose_secrets else redact(model, {"result": result})["result"]
