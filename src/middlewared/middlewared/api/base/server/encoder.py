import json
from typing import Any

from truenas_api_client import ejson

from ..fields import is_model
from ..models import dump

__all__ = ["encode"]


class JSONEncoder(ejson.JSONEncoder):
    def default(self, obj: Any) -> Any:
        # Comes first, because the client encodes any dataclass, and would show the secrets
        return dump(obj) if is_model(obj) else super().default(obj)  # type: ignore[no-untyped-call]


def encode(data: Any, **kwargs: Any) -> str:
    """Make JSON for a client, the audit log or the database. Secrets of API objects are hidden."""
    return json.dumps(data, cls=JSONEncoder, **kwargs)
