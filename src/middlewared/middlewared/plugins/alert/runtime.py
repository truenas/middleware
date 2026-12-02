from __future__ import annotations

import copy
from datetime import timezone
from itertools import zip_longest
import time
from typing import Any
import uuid

from truenas_api_client.exc import ReserveFDException
from truenas_pylicensed.features import LicenseFeature

from middlewared.alert.applicability import Applicability, class_rule_name, source_rule_name
from middlewared.alert.base import (
    Alert,
    AlertClass,
    AlertLevel,
    AlertSource,
    OneShotAlertClass,
    UnavailableException,
)
from middlewared.alert.base import (
    AlertService as _AlertService,
)
from middlewared.api.current import SupportNewTicketEnterprise
from middlewared.plugins.failover_.constants import NETWORK_ERRORS
from middlewared.service import ServiceContext
from middlewared.service_exception import CallError
from middlewared.utils.entitlements import get_facts
from middlewared.utils.html_text import html_to_text
from middlewared.utils.time_utils import utc_now

from .alert_classes import (
    AlertSourceRunFailedAlert,
    AlertSourceRunFailedOnBackupNodeAlert,
    AutomaticAlertFailedAlert,
)
from .serialize import AlertClasses, AlertSerializer, get_alert_level, get_alert_policy, partition
from .state import FAILOVER_ALERTS_BACKOFF_SECS, AlertFailoverInfo, AlertState

# Source/class pairs already reported as disagreeing. Logged once per pair, since a declaration
# cannot change while the process lives.
_REPORTED_INAPPLICABLE_CLASSES: set[tuple[str, str]] = set()


async def get_applicability(context: ServiceContext, state: AlertState) -> Applicability:
    """Every applicability answer for this system, from one reading of the facts.

    The single owner of that reading. Held across calls so that a run and the send that follows
    it -- separate jobs -- cannot disagree within one cycle; dropped on
    ``system.post_license_update``.

    A `None` license is never held: ``get_license`` returns `None` both for an unlicensed system
    and for one whose license daemon did not answer, so caching it would strand a licensed system
    on a single failed read until its next upload or reboot.
    """
    if state.applicability is not None:
        return state.applicability

    applicability = Applicability(await context.to_thread(get_facts))
    if applicability.facts.license is not None:
        state.applicability = applicability

    return applicability


async def invalidate_applicability(state: AlertState) -> None:
    state.applicability = None


async def process_alerts(context: ServiceContext, state: AlertState) -> None:
    if not await should_run_or_send_alerts(context):
        return

    valid_alerts = copy.deepcopy(state.alerts)
    await run_alerts(context, state)

    expire_alerts(state)

    if not await should_run_or_send_alerts(context):
        state.alerts = valid_alerts
        return

    await context.call2(context.s.alert.send_alerts)


async def send_alerts(context: ServiceContext, state: AlertState) -> None:
    if await context.middleware.call("system.state") != "READY":
        state.send_alerts_on_ready = True
        return

    applicability: Applicability = await context.call2(context.s.alert.applicability)
    classes: AlertClasses = (await context.call2(context.s.alertclasses.config)).classes

    now = utc_now()
    for policy_name, policy in state.policies.items():
        gone_alerts, new_alerts = policy.receive_alerts(now, state.alerts)

        await _dispatch_policy_to_services(context, state, policy_name, applicability, classes, gone_alerts, new_alerts)

        if policy_name == "IMMEDIATELY":
            await _handle_immediate_policy(context, applicability, gone_alerts, new_alerts)


def _visible_service_alerts(
    alerts: list[Alert[Any]], applicability: Applicability, classes: AlertClasses, service_level: AlertLevel
) -> list[Alert[Any]]:
    """Alerts that apply to this system, at or above `service_level`, whose policy is not ``NEVER``."""
    result: list[Alert[Any]] = []
    for alert in alerts:
        if not applicability.class_applies(type(alert.instance)):
            continue
        if get_alert_level(alert, classes).value < service_level.value:
            continue
        if get_alert_policy(alert, classes) == "NEVER":
            continue

        result.append(alert)

    return result


def _policy_alerts(
    alerts: list[Alert[Any]],
    applicability: Applicability,
    classes: AlertClasses,
    service_level: AlertLevel,
    policy_name: str,
) -> list[Alert[Any]]:
    """Alerts that apply to this system, at or above `service_level`, whose policy is exactly `policy_name`."""
    result: list[Alert[Any]] = []
    for alert in alerts:
        if not applicability.class_applies(type(alert.instance)):
            continue
        if get_alert_level(alert, classes).value < service_level.value:
            continue
        if get_alert_policy(alert, classes) != policy_name:
            continue

        result.append(alert)

    return result


def _remove_matching_pairs(gone: list[Alert[Any]], new: list[Alert[Any]]) -> None:
    """Drop a gone/new pair in place when both share the same alert class and key (i.e. nothing changed)."""
    for gone_alert in list(gone):
        for new_alert in new:
            if gone_alert.instance.config.name == new_alert.instance.config.name and gone_alert.key == new_alert.key:
                gone.remove(gone_alert)
                new.remove(new_alert)
                break


def _undismissed(alerts: list[Alert[Any]]) -> list[Alert[Any]]:
    result: list[Alert[Any]] = []
    for alert in alerts:
        if not alert.dismissed:
            result.append(alert)

    return result


async def _dispatch_policy_to_services(
    context: ServiceContext,
    state: AlertState,
    policy_name: str,
    applicability: Applicability,
    classes: AlertClasses,
    gone_alerts: list[Alert[Any]],
    new_alerts: list[Alert[Any]],
) -> None:
    for alert_service_desc in await context.call2(context.s.alertservice.query, [["enabled", "=", True]]):
        service_level = AlertLevel[alert_service_desc.level]

        service_alerts = _visible_service_alerts(state.alerts, applicability, classes, service_level)
        service_gone_alerts = _policy_alerts(gone_alerts, applicability, classes, service_level, policy_name)
        service_new_alerts = _policy_alerts(new_alerts, applicability, classes, service_level, policy_name)

        _remove_matching_pairs(service_gone_alerts, service_new_alerts)

        if not service_gone_alerts and not service_new_alerts:
            continue

        factory = _AlertService.by_name[alert_service_desc.attributes.type]
        alert_service = factory(context.middleware, alert_service_desc.attributes)

        alerts = _undismissed(service_alerts)
        service_gone_alerts = _undismissed(service_gone_alerts)
        service_new_alerts = _undismissed(service_new_alerts)

        if alerts or service_gone_alerts or service_new_alerts:
            try:
                await alert_service.send(alerts, service_gone_alerts, service_new_alerts)
            except Exception:
                context.logger.error(
                    "Error in alert service %r",
                    alert_service_desc.attributes.type,
                    exc_info=True,
                )


async def _handle_immediate_policy(
    context: ServiceContext,
    applicability: Applicability,
    gone_alerts: list[Alert[Any]],
    new_alerts: list[Alert[Any]],
) -> None:
    as_ = AlertSerializer(context, applicability)

    await _emit_alert_events(context, as_, gone_alerts, new_alerts)
    await _send_alert_mail(context, new_alerts)

    if (await context.call2(context.s.truenas.entitlements.check, LicenseFeature.SUPPORT)).entitled:
        await _maybe_open_proactive_support_ticket(context, as_, gone_alerts, new_alerts)


async def _emit_alert_events(
    context: ServiceContext, as_: AlertSerializer, gone_alerts: list[Alert[Any]], new_alerts: list[Alert[Any]]
) -> None:
    for alert in gone_alerts:
        if await as_.should_show_alert(alert):
            send_alert_deleted_event(context, alert)

    for alert in new_alerts:
        if await as_.should_show_alert(alert):
            context.middleware.send_event(
                "alert.list",
                "ADDED",
                id=alert.uuid,
                fields=await as_.serialize(alert),
            )


async def _send_alert_mail(context: ServiceContext, new_alerts: list[Alert[Any]]) -> None:
    for alert in new_alerts:
        if alert.mail:
            await context.call2(context.s.mail.send, alert.mail)


async def _maybe_open_proactive_support_ticket(
    context: ServiceContext, as_: AlertSerializer, gone_alerts: list[Alert[Any]], new_alerts: list[Alert[Any]]
) -> None:
    gone_proactive_support_alerts: list[Alert[Any]] = []
    for alert in gone_alerts:
        if (
            alert.instance.config.proactive_support
            and await as_.proactive_support(alert)
            and alert.instance.config.proactive_support_notify_gone
        ):
            gone_proactive_support_alerts.append(alert)

    new_proactive_support_alerts: list[Alert[Any]] = []
    for alert in new_alerts:
        if alert.instance.config.proactive_support and await as_.proactive_support(alert):
            new_proactive_support_alerts.append(alert)

    if not gone_proactive_support_alerts and not new_proactive_support_alerts:
        return

    if not await context.call2(context.s.support.is_available_and_enabled):
        return

    support = await context.call2(context.s.support.config)

    msg: list[str] = []
    if gone_proactive_support_alerts:
        msg.append("The following alerts were cleared:")
        for alert in gone_proactive_support_alerts:
            msg.append(f"* {html_to_text(alert.formatted)}")
    if new_proactive_support_alerts:
        msg.append("The following new alerts appeared:")
        for alert in new_proactive_support_alerts:
            msg.append(f"* {html_to_text(alert.formatted)}")

    serial: str = (await context.middleware.call("system.dmidecode_info"))["system-serial-number"]

    for name, verbose_name in await context.call2(context.s.support.fields):
        value = getattr(support, name)
        if value:
            msg += ["", "{}: {}".format(verbose_name, value)]

    msg_str: str = "\n".join(msg)

    job = await context.call2(
        context.s.support.new_ticket,
        SupportNewTicketEnterprise(
            title="Automatic alert (%s)" % serial,
            body=msg_str,
            attach_debug=False,
            category="Hardware",
            criticality="Loss of Functionality",
            environment="Production",
            name="Automatic Alert",
            email="auto-support@truenas.com",
            phone="-",
        ),
    )
    await job.wait()
    if job.error:
        await context.call2(
            context.s.alert.oneshot_create,
            AutomaticAlertFailedAlert(serial=serial, alert=msg_str, error=str(job.error)),
        )


async def should_run_or_send_alerts(context: ServiceContext) -> bool:
    if await context.middleware.call("system.state") != "READY":
        return False

    if await context.middleware.call("failover.licensed"):
        status: str = await context.middleware.call("failover.status")
        if status == "BACKUP" or await context.middleware.call("failover.in_progress"):
            return False

    return True


async def get_failover_info(context: ServiceContext, state: AlertState) -> AlertFailoverInfo:
    this_node, other_node = "A", "B"
    run_on_backup_node = False

    past_failover_blackout = time.monotonic() > state.blocked_failover_alerts_until

    if await context.middleware.call("failover.licensed"):
        if await context.middleware.call("failover.node") != "A":
            this_node, other_node = "B", "A"

        if past_failover_blackout:
            args: tuple[list[Any], dict[str, Any]] = ([], {"timeout": 2, "connect_timeout": 2})

            # Do not run on backup if there is a software version mismatch
            try:
                rem_ver = await context.middleware.call("failover.call_remote", "system.version", *args)
                run_on_backup_node = (await context.middleware.call("system.version")) == rem_ver
            except Exception:
                pass

            # Do not run on backup if the other node is not READY
            if run_on_backup_node:
                try:
                    run_on_backup_node = (
                        await context.middleware.call("failover.call_remote", "system.state", *args)
                    ) == "READY"
                except Exception:
                    pass

            # Do not run on backup if the other node is not BACKUP
            if run_on_backup_node:
                try:
                    run_on_backup_node = (
                        await context.middleware.call("failover.call_remote", "system.status", *args)
                    ) == "BACKUP"
                except Exception:
                    pass

            if run_on_backup_node:
                # If BACKUP node is in good shape, check whether it
                # has been booted for long enough.
                try:
                    run_on_backup_node = (
                        await context.middleware.call("failover.call_remote", "system.time_info", *args)
                    )["uptime_seconds"] > FAILOVER_ALERTS_BACKOFF_SECS
                except Exception:
                    pass

    return AlertFailoverInfo(
        this_node=this_node,
        other_node=other_node,
        run_on_backup_node=run_on_backup_node,
        past_failover_blackout=past_failover_blackout,
    )


def source_run_gates_pass(source: type[AlertSource], fi: AlertFailoverInfo) -> bool:
    """Whether the failover-related gates let `source` run this tick.

    `post_failover_blackout` is a time window: a source whose answer is unreliable right after a
    failover stays quiet until the window closes, whatever the license says. `require_stable_peer`
    asks whether a peer was found in a state worth talking to, so it is only ever satisfied where
    there is a peer.
    """
    if source.post_failover_blackout and not fi.past_failover_blackout:
        return False

    if source.require_stable_peer and not fi.run_on_backup_node:
        return False

    return True


async def handle_locked_alert_source(
    context: ServiceContext,
    state: AlertState,
    name: str,
    this_node: str,
    other_node: str,
) -> tuple[list[Alert[Any]], list[Alert[Any]], set[str]]:
    this_node_alerts: list[Alert[Any]] = []
    other_node_alerts: list[Alert[Any]] = []
    locked = state.blocked_sources[name]
    if locked:
        context.logger.debug("Not running alert source %r because it is blocked", name)
        for i in filter(lambda x: x.source == name, state.alerts):
            if i.node == this_node:
                this_node_alerts.append(i)
            elif i.node == other_node:
                other_node_alerts.append(i)
    return this_node_alerts, other_node_alerts, locked


def alert_to_dict(alert: Alert[Any]) -> dict[str, Any]:
    """The form in which `alert.run_source` passes alerts between controllers."""
    return dict(alert.__dict__, instance=None, klass=alert.instance.config.name, args=alert.instance.args())


def _naive_utc(value: Any) -> Any:
    """The alert runtime keeps naive UTC timestamps, and JSON turns them into timezone-aware ones."""
    if value is not None and value.tzinfo is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


def alert_from_dict(alert: dict[str, Any]) -> Alert[Any]:
    """The reverse of `alert_to_dict`: the alert as the controller that sent it has it, to the second."""
    return Alert(
        AlertClass.by_name[alert["klass"]].from_args(alert["args"]),
        datetime=_naive_utc(alert["datetime"]),
        last_occurrence=_naive_utc(alert["last_occurrence"]),
        node=alert["node"],
        dismissed=alert["dismissed"],
        mail=alert["mail"],
        _uuid=alert["uuid"],
        _source=alert["source"],
        _key=alert["key"],
        _text=alert["text"],
    )


async def run_other_node_alert_source(
    context: ServiceContext, alert_source: AlertSource, current_alerts: list[Alert[Any]]
) -> list[Alert[Any]]:
    name = alert_source.name
    keys = ("datetime", "last_occurrence", "dismissed", "mail")
    other_node_alerts: list[Alert[Any]] = []
    try:
        try:
            args: list[Any] = [name]
            # The other controller limits the size of the request, unlike that of the result, so only a source that
            # reconciles is sent its current alerts.
            if type(alert_source).reconcile is not AlertSource.reconcile:
                args.append([alert_to_dict(alert) for alert in current_alerts])
            for alert in await context.middleware.call("failover.call_remote", "alert.run_source", args):
                klass = AlertClass.by_name[alert["klass"]]
                instance = klass.from_args(alert["args"])
                other_node_alerts.append(
                    Alert(
                        instance,
                        **{k: v for k, v in alert.items() if k in keys},
                        _source=alert["source"],
                        _key=alert["key"],
                    )
                )
        except CallError as e:
            if e.errno not in NETWORK_ERRORS + (CallError.EALERTCHECKERUNAVAILABLE,):
                raise
    except ReserveFDException:
        context.logger.debug("Failed to reserve a privileged port")
    except Exception as e:
        other_node_alerts = [
            Alert(AlertSourceRunFailedOnBackupNodeAlert(source_name=name, traceback=str(e)), _source=name)
        ]

    return other_node_alerts


async def run_alerts(context: ServiceContext, state: AlertState) -> None:
    applicability: Applicability = await context.call2(context.s.alert.applicability)
    fi = await get_failover_info(context, state)
    for k, source_lock in list(state.sources_locks.items()):
        if source_lock.expires_at <= time.monotonic():
            await context.call2(context.s.alert.unblock_source, k)

    excluded = {
        alert_source.name
        for alert_source in state.alert_sources.values()
        if not applicability.source_runs(type(alert_source))
    }
    if excluded:
        # Drop what an excluded source persisted from the policies too, or a policy that still
        # remembers one reports it as gone and an alert service announces a resolution that
        # never happened.
        dropped, state.alerts = partition(lambda alert: alert.source in excluded, state.alerts)
        for dropped_alert in dropped:
            for policy in state.policies.values():
                policy.delete_alert(dropped_alert)

    for alert_source in state.alert_sources.values():
        if alert_source.name in excluded:
            continue

        if not source_run_gates_pass(type(alert_source), fi):
            continue

        if not alert_source.schedule.should_run(utc_now(), state.alert_source_last_run[alert_source.name]):
            continue

        state.alert_source_last_run[alert_source.name] = utc_now()

        this_node_alerts, other_node_alerts, locked = await handle_locked_alert_source(
            context, state, alert_source.name, fi.this_node, fi.other_node
        )
        if not locked:
            context.logger.trace("Running alert source: %r", alert_source.name)  # type: ignore[attr-defined]
            current_alerts = [a for a in state.alerts if a.source == alert_source.name]
            try:
                this_node_alerts = await run_source(
                    context, state, alert_source.name, [a for a in current_alerts if a.node == fi.this_node]
                )
            except UnavailableException:
                pass

            if fi.run_on_backup_node and alert_source.run_on_backup_node:
                other_node_alerts = await run_other_node_alert_source(
                    context, alert_source, [a for a in current_alerts if a.node == fi.other_node]
                )

        for talert, oalert in zip_longest(this_node_alerts, other_node_alerts, fillvalue=None):
            if talert is not None:
                talert.node = fi.this_node
                handle_alert(context, state, talert, applicability)
            if oalert is not None:
                oalert.node = fi.other_node
                handle_alert(context, state, oalert, applicability)

        state.alerts = [a for a in state.alerts if a.source != alert_source.name] + this_node_alerts + other_node_alerts


def handle_alert(context: ServiceContext, state: AlertState, alert: Alert[Any], applicability: Applicability) -> None:
    if not applicability.class_applies(type(alert.instance)):
        key = (alert.source or "", alert.instance.config.name)
        if key not in _REPORTED_INAPPLICABLE_CLASSES:
            _REPORTED_INAPPLICABLE_CLASSES.add(key)
            source = state.alert_sources.get(alert.source)
            context.logger.error(
                "%s: produced a %r alert, but that class does not apply to this system. The "
                "alert will be stored and never shown. The source applies to %s, the class to "
                "%s.",
                alert.source or "alert.oneshot_create",
                alert.instance.config.name,
                source_rule_name(type(source)) if source is not None else "no source rule",
                class_rule_name(type(alert.instance)),
            )

    existing_alert: Alert[Any] | None = None
    for a in state.alerts:
        if (a.node, a.source, a.instance.config.name, a.key) == (
            alert.node,
            alert.source,
            alert.instance.config.name,
            alert.key,
        ):
            existing_alert = a
            break

    if existing_alert is None:
        alert.uuid = str(uuid.uuid4())
    else:
        alert.uuid = existing_alert.uuid
    if existing_alert is None:
        alert.datetime = alert.datetime or utc_now()
        if alert.datetime.tzinfo is not None:
            alert.datetime = alert.datetime.astimezone(timezone.utc).replace(tzinfo=None)
    else:
        alert.datetime = existing_alert.datetime
    alert.last_occurrence = utc_now()
    if existing_alert is None:
        alert.dismissed = False
    else:
        alert.dismissed = existing_alert.dismissed


def expire_alerts(state: AlertState) -> None:
    state.alerts = list(filter(lambda alert: not should_expire_alert(alert), state.alerts))


def should_expire_alert(alert: Alert[Any]) -> bool:
    if isinstance(alert.instance, OneShotAlertClass):
        if alert.instance.config.expires_after is not None:
            return alert.last_occurrence < utc_now() - alert.instance.config.expires_after

    return False


async def run_source(
    context: ServiceContext, state: AlertState, source_name: str, current_alerts: list[Alert[Any]]
) -> list[Alert[Any]]:
    alert_source = state.alert_sources[source_name]

    start = time.monotonic()
    try:
        alerts = (await alert_source.reconcile(current_alerts)) or []
    except UnavailableException:
        raise
    except Exception as e:
        if source_name not in state.alert_sources_errors:
            context.logger.error("Error checking for alert %r", alert_source.name, exc_info=True)
            state.alert_sources_errors.add(source_name)

        alerts = [
            Alert(
                AlertSourceRunFailedAlert(
                    source_name=alert_source.name,
                    traceback=str(e),
                )
            )
        ]
    else:
        state.alert_sources_errors.discard(source_name)
        if not isinstance(alerts, list):
            alerts = [alerts]
    finally:
        run_time = time.monotonic() - start
        source_stat = state.sources_run_times[source_name]
        source_stat["last"] = source_stat["last"][-9:] + [run_time]
        source_stat["max"] = max(source_stat["max"], run_time)
        source_stat["total_count"] += 1
        source_stat["total_time"] += run_time

    keys: set[str] = set()
    unique_alerts: list[Alert[Any]] = []
    for alert in alerts:
        if alert.key in keys:
            continue

        keys.add(alert.key)
        unique_alerts.append(alert)
    alerts = unique_alerts

    for alert in alerts:
        alert.source = source_name

    return alerts


async def send_alert_changed_event(context: ServiceContext, applicability: Applicability, alert: Alert[Any]) -> None:
    as_ = AlertSerializer(context, applicability)
    if await as_.should_show_alert(alert):
        context.middleware.send_event("alert.list", "CHANGED", id=alert.uuid, fields=await as_.serialize(alert))


def send_alert_deleted_event(context: ServiceContext, alert: Alert[Any]) -> None:
    context.middleware.send_event("alert.list", "REMOVED", id=alert.uuid)
