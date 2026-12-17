from __future__ import annotations

import logging

from truenas_connect_utils.status import Status

from middlewared.service import ServiceContext

from .finalize_registration import status_update
from .utils import CONFIGURED_TNC_STATES

logger = logging.getLogger('truenas_connect')


async def state_check_impl(context: ServiceContext, restart_ui: bool = False) -> None:
    tnc_config = await context.call2(context.s.tn_connect.config)
    if tnc_config.status == Status.REGISTRATION_FINALIZATION_WAITING.name:
        logger.debug(
            'Registration finalization failed as middleware was restarted while waiting '
            'for TNC registration finalization'
        )
        # This means middleware got restarted or the system was rebooted while we were waiting for
        # registration to finalize, so in this case we set the state to registration failed
        await status_update(context, Status.REGISTRATION_FINALIZATION_FAILED)
    elif tnc_config.status == Status.CERT_GENERATION_IN_PROGRESS.name:
        logger.debug('Middleware started and cert generation is in progress, initiating process')
        context.middleware.create_task(context.call2(context.s.tn_connect.acme.initiate_cert_generation))
    elif tnc_config.status in (
        Status.CERT_GENERATION_SUCCESS.name, Status.CERT_RENEWAL_SUCCESS.name,
    ):
        logger.debug('Middleware started and cert generation is already successful, updating UI')
        context.middleware.create_task(context.call2(context.s.tn_connect.acme.update_ui))
    elif tnc_config.status in (
        Status.CERT_RENEWAL_IN_PROGRESS.name, Status.CERT_RENEWAL_FAILURE.name,
    ):
        # CERT_RENEWAL_FAILURE is included so a box that booted after a failed renewal re-attempts
        # it. renew_cert re-runs check_renewal_needed and no-ops if renewal is not actually due, and
        # a 401 there now routes into the unset path.
        logger.debug('Middleware started and cert renewal needs to be (re)attempted, initiating process')
        context.middleware.create_task(context.call2(context.s.tn_connect.acme.renew_cert))

    if tnc_config.status in CONFIGURED_TNC_STATES:
        logger.debug('Triggering heartbeat start')
        context.middleware.create_task(context.call2(context.s.tn_connect.heartbeat_start))
        context.middleware.create_task(context.call2(context.s.tn_connect.hostname.refresh_details))
        if restart_ui:
            logger.debug('Restarting UI')
            await context.call2(context.s.system.general.ui_restart, 2)

    # truenas-connectd follows TrueNAS Connect: this starts it at boot and on failover, or stops it.
    context.middleware.create_task(context.call2(context.s.tn_connect.connectd_sync))
