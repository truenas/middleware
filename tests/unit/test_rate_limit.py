import asyncio
from socket import AF_INET, AF_UNIX

import pytest

from middlewared.utils.origin import ConnectionOrigin, TNConnectdSession
from middlewared.utils.rate_limit.cache import RL_CACHE, RateLimitCache, RateLimitConfig

METHOD = "auth.login_ex"


@pytest.fixture(autouse=True)
def empty_cache():
    RL_CACHE.clear()
    yield
    RL_CACHE.clear()


def remote_session(key_id, session_id="session-1", rem_addr="203.0.113.7"):
    return ConnectionOrigin(
        family=AF_INET,
        rem_addr=rem_addr,
        tn_connectd=TNConnectdSession(session_id=session_id, key_id=key_id, path_addr=None),
    )


def is_limited(origin):
    """What `Middleware` does for each call without authentication"""
    consumer = asyncio.run(RateLimitCache.add(METHOD, origin))
    return consumer is not None and RateLimitCache.rate_limit_exceeded(METHOD, consumer)


def test_remote_sessions_are_limited_by_key():
    # A new session and address (or none) for every attempt makes no difference
    for i in range(RateLimitConfig.max_calls):
        assert not is_limited(remote_session("key-1", f"session-{i}", f"203.0.113.{i}" if i % 2 else None))

    assert is_limited(remote_session("key-1", "another-session", "198.51.100.1"))
    # Another key, and a direct client with the same address, have limits of their own
    assert not is_limited(remote_session("key-2"))
    assert not is_limited(ConnectionOrigin(family=AF_INET, rem_addr="203.0.113.7", rem_port=5678))


@pytest.mark.parametrize("origin", [None, ConnectionOrigin(family=AF_UNIX, pid=1, uid=0, gid=0)])
def test_local_origins_are_not_limited(origin):
    assert not any(is_limited(origin) for _ in range(RateLimitConfig.max_calls + 1))
