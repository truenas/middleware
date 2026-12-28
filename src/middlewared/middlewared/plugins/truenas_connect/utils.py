from __future__ import annotations

from collections.abc import Awaitable, Callable
import datetime
import errno
import logging
import math
import re
import typing

from truenas_connect_utils.exceptions import CallError as TNCCallError
from truenas_connect_utils.exceptions import UnauthorizedError
from truenas_connect_utils.status import Status
from urllib3.util.retry import Retry

from middlewared.service_exception import CallError

if typing.TYPE_CHECKING:
    from middlewared.service import ServiceContext


logger = logging.getLogger('truenas_connect')


CERT_RENEW_DAYS = 5
CLAIM_TOKEN_CACHE_KEY = 'truenas_connect_claim_token'
CONFIGURED_TNC_STATES = (
    Status.CONFIGURED.name,
    Status.CERT_RENEWAL_IN_PROGRESS.name,
    Status.CERT_RENEWAL_SUCCESS.name,
    # A renewal failure still leaves a configured box (enabled, serving its old cert with a live
    # registration). The heartbeat must keep running in this state so it can receive a 401 and
    # self-unset if the node was deregistered cloud-side; IP sync should likewise continue.
    Status.CERT_RENEWAL_FAILURE.name,
)
HEARTBEAT_INTERVAL = 120
# How long the heartbeat keeps retrying after the first failure in a streak before it gives up and
# alerts. The alert text states this figure in prose, so keep the two in step.
HEARTBEAT_MAX_ELAPSED_DAYS = 7
TNC_CERT_PREFIX = 'truenas_connect_'
TNC_HOSTNAME_DETAILS_KEY = 'truenas_connect_hostname_details'
TNC_IPS_CACHE_KEY = 'truenas_connect_sync_ips'
# An origin exactly as a browser sends it in `Origin`: https with a lowercase host name, or http to
# the machine itself (local development, CI), and an optional port. It also keeps what reaches the
# nginx configuration to these characters.
ALLOWED_ORIGIN_RE = re.compile(
    r'(https://[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)*|http://(localhost|127\.0\.0\.1))'
    r'(:[0-9]{1,5})?'
)
# A 401 means TNC no longer knows this system, so it is handled once and never retried.
# Only failures that come back quickly are retried. A read timeout or a 504 has already used up the call timeout.
# POST is allowed because the DNS challenge is the only POST sent with these retries and it is safe to repeat.
TNC_RETRIES = Retry(
    total=2, read=False, allowed_methods=None, backoff_factor=0.5,
    status_forcelist=[code for code in range(400, 600) if code not in (401, 504)], raise_on_status=False,
)


async def call_tnc(
    context: ServiceContext, func: Callable[..., Awaitable[dict[str, typing.Any]]], *args: typing.Any,
    handle_tnc_deregistration: bool = True,
) -> dict[str, typing.Any]:
    """Return the result of the TNC client call `func(*args, retries=TNC_RETRIES)`.
    A 401 unsets TNC before the error is raised, unless `handle_tnc_deregistration` is False.
    Library errors are raised as middleware CallError.
    """
    try:
        return await func(*args, retries=TNC_RETRIES)
    except UnauthorizedError as e:
        if handle_tnc_deregistration:
            logger.info('TNC request returned 401, unsetting TNC')
            await context.call2(context.s.tn_connect.handle_deregistration)
        raise CallError(e.errmsg, errno.EACCES)
    except TNCCallError as e:
        raise CallError(e.errmsg)


def get_unset_payload() -> dict[str, typing.Any]:
    return {
        'registration_details': {},
        'jwt_token': None,
        'status': Status.DISABLED.name,
        'certificate': None,
        'last_heartbeat_failure_datetime': None,
        'remote_access_enabled': False,
        # A new key is created when it is needed.
        'system_private_key': None,
        'system_public_key': None,
    }


def calculate_sleep(failure_dt_str: str | None, base_sleep: int = 60) -> int | None:
    """
    Calculates the number of seconds to sleep before the next retry.

    Behavior:
      - If no failure datetime is provided, returns base_sleep (default 60 seconds).
      - If the provided datetime is in the future, returns None.
      - If more than HEARTBEAT_MAX_ELAPSED_DAYS days have elapsed since the failure datetime,
        returns None.
      - Otherwise, uses an exponential backoff schedule:
          * First 3 attempts use a sleep time of base_sleep seconds.
          * Next 3 attempts use a sleep time of base_sleep × 2 seconds.
          * Next 3 attempts use a sleep time of base_sleep × 4 seconds, and so on.

        Within each group, the next attempt is scheduled exactly
        at group_interval seconds after the previous attempt.
        If the calculated sleep time is 0 or negative (i.e. we're past the scheduled time),
        returns None (meaning no sleep is needed; try immediately).

    Args:
        failure_dt_str: ISO format datetime string of when the first failure occurred.
                       Used to calculate elapsed time and determine the appropriate retry
                       group and sleep interval. If None, returns base_sleep immediately.
        base_sleep: Base interval in seconds for the exponential backoff calculation.
                   Each retry group uses base_sleep × 2^group_number as the sleep interval.
                   Defaults to 60 seconds if not provided. Higher values result in more
                   conservative retry schedules with longer delays between attempts.
    """
    # If no failure datetime is provided, return base_sleep.
    if not failure_dt_str:
        return base_sleep

    try:
        # Parse the failure datetime (expects ISO format).
        first_failure = datetime.datetime.fromisoformat(failure_dt_str)
    except Exception as e:
        raise ValueError(f'Invalid datetime string: {failure_dt_str}') from e

    now = datetime.datetime.now(tz=datetime.timezone.utc)

    # If the given failure time is in the future, return None.
    if first_failure > now:
        return None

    elapsed = (now - first_failure).total_seconds()
    max_elapsed = HEARTBEAT_MAX_ELAPSED_DAYS * 24 * 3600

    # Past the retry window the caller gives up, so there is nothing left to sleep for.
    if elapsed > max_elapsed:
        return None

    # Determine the retry group based on elapsed time.
    # Each group has 3 attempts, each separated by a sleep interval.
    group = 0
    cumulative = 0  # cumulative time in seconds of all complete groups before the current group

    while True:
        # Sleep interval for the current group
        group_sleep = base_sleep * (2 ** group)
        # Total time allotted for 3 attempts in the current group
        group_total = 3 * group_sleep

        if elapsed < cumulative + group_total:
            # Determine the number of attempts already done within this group.
            attempt_in_group = int((elapsed - cumulative) // group_sleep)
            # The next attempt is scheduled after (attempt_in_group + 1) intervals in the group.
            next_attempt_time = cumulative + (attempt_in_group + 1) * group_sleep

            sleep_needed = next_attempt_time - elapsed
            # If the scheduled retry time has already passed, return None.
            if sleep_needed <= 0:
                return None
            else:
                return int(math.ceil(sleep_needed))
        else:
            cumulative += group_total
            group += 1
