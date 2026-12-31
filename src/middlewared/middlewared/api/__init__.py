from .base.decorator import api_method, private_method
from .base.event import Event

API_LOADING_FORBIDDEN = False
CURRENT_VERSION = "v28.0.0"

__all__ = ["api_method", "private_method", "Event", "API_LOADING_FORBIDDEN", "CURRENT_VERSION"]
