from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
import errno
from logging import Logger
import sqlite3
import threading
import time
from typing import Literal

from truenas_pymetrics.config import DATABASE_PATH
from truenas_pymetrics.store import Reader

from middlewared.service import CallError

__all__ = ("GateReason", "QueryGate")

type GateReason = Literal["FAILOVER", "SYSTEM_DATASET"]

# How long a closing gate waits for the open queries, in seconds. A failover has only a few seconds.
CLOSE_TIMEOUT = 1.0
INTERRUPT_INTERVAL = 0.005


class QueryGate:
    """Lets queries open the metrics database, and stops them before the system dataset is unmounted.

    A query that has the file open keeps the pool busy. The export of the pool in a failover then fails, and the
    controller reboots."""

    def __init__(self, logger: Logger) -> None:
        self.logger = logger
        self.changed = threading.Condition()
        self.closed_by: set[GateReason] = set()
        # The queries that run. The value is None while a query opens the file.
        self.queries: dict[object, Reader | None] = {}

    def check(self) -> None:
        if self.closed_by:
            raise CallError(
                "The metrics are not available during a failover, on the standby controller and while the system "
                "dataset moves",
                errno.EBUSY,
            )

    @contextmanager
    def reader(self) -> Iterator[Reader]:
        """Open the database for one query. An error of the database, or a gate that closes, raises a CallError."""
        query = object()
        with self.changed:
            self.check()
            self.queries[query] = None
        try:
            # This can hang on a pool that does not answer, and close() must not wait for the lock then
            with Reader(DATABASE_PATH, check=self.check) as reader:
                self.queries[query] = reader
                yield reader
        except sqlite3.Error as error:
            self.check()
            raise CallError(f"Cannot read the metrics: {error}") from error
        finally:
            with self.changed:
                del self.queries[query]
                self.changed.notify_all()

    def close(self, reason: GateReason) -> None:
        """Refuse new queries and stop the open ones. Return when their files are closed, or after CLOSE_TIMEOUT."""
        end = time.monotonic() + CLOSE_TIMEOUT
        with self.changed:
            self.closed_by.add(reason)
            while self.queries and (left := end - time.monotonic()) > 0:
                for reader in self.queries.values():
                    if reader is not None:
                        # SQLite forgets an interrupt that arrives between two statements, so one is not enough
                        reader.interrupt()
                self.changed.wait(min(left, INTERRUPT_INTERVAL))
            still_open = len(self.queries)
        if still_open:
            self.logger.error("%d metrics queries did not stop in %s seconds", still_open, CLOSE_TIMEOUT)

    def open(self, reason: GateReason) -> None:
        """Allow queries again, unless the gate is also closed for another reason."""
        with self.changed:
            self.closed_by.discard(reason)
