# Copyright (c) - iXsystems Inc. dba TrueNAS
#
# Licensed under the terms of the TrueNAS Enterprise License Agreement
# See the file LICENSE.IX for complete terms and conditions

import threading
import time


class PlannedTakeover:
    """
    The announcement that the other controller's `failover.become_passive` sends just before it resets itself.

    A takeover soon after it may start fenced without checking the other controller's reservation keys. That
    check only keeps this controller from preempting one that is still running, and the controller that announced
    resets itself next. Preempting its reservations is what fences it.
    """

    def __init__(self, max_age, clock=time.monotonic):
        self._max_age = max_age
        self._clock = clock
        self._lock = threading.Lock()
        self._announced = None

    def announce(self):
        with self._lock:
            self._announced = self._clock()

    def take(self):
        """True for the first takeover within `max_age` seconds of an announcement. Each announcement counts once."""
        with self._lock:
            announced, self._announced = self._announced, None
        return announced is not None and self._clock() - announced <= self._max_age
