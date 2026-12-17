from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import logging
from typing import TYPE_CHECKING, Any
import uuid

from truenas_acme_utils.ari import fetch_renewal_info
from truenas_connect_utils.acme import acme_config as acme_config_from_tnc
from truenas_connect_utils.acme import create_cert
from truenas_connect_utils.status import Status
from truenas_crypto_utils.read import get_cert_id

from middlewared.plugins.certificate.utils import CERT_TYPE_EXISTING
from middlewared.service import CallError, Service, job, private
from middlewared.service_exception import InstanceNotFound
from middlewared.utils.time_utils import utc_now

from .internal import config_internal, set_status
from .utils import CERT_RENEW_DAYS, TNC_CERT_PREFIX, call_tnc

if TYPE_CHECKING:
    from middlewared.job import Job
    from middlewared.main import Middleware


logger = logging.getLogger('truenas_connect')
# renew_certs and the boot/failover state check both reach renew_cert; the second must re-check the new cert.
RENEW_LOCK = asyncio.Lock()


class TNCACMEService(Service):

    class Config:
        private = True
        namespace = 'tn_connect.acme'

    @private
    async def config(self) -> dict[str, Any]:
        tnc_config = await config_internal(self.context)
        return await call_tnc(self.context, acme_config_from_tnc, tnc_config)

    @private
    async def update_ui(self, start_heartbeat: bool = True) -> None:
        logger.debug('Updating UI with TNC cert')
        config = await self.call2(self.s.tn_connect.config)
        if config.certificate is None:
            # Just some sanity testing
            logger.error('TNC cert configuration failed')
            await set_status(self.context, Status.CERT_CONFIGURATION_FAILURE.name)
        else:
            logger.debug('TNC cert configured successfully')
            await set_status(self.context, Status.CONFIGURED.name)
            if start_heartbeat:
                logger.debug('Initiating TNC heartbeat')
                self.middleware.create_task(self.call2(self.s.tn_connect.heartbeat_start))
            # Let's restart UI now
            # TODO: Hash this out with everyone
            await self.call2(self.s.system.general.ui_restart, 2)
            if await self.middleware.call('failover.licensed'):
                # We would like to make sure nginx is reloaded on the remote controller as well
                logger.debug('Restarting UI on remote controller')
                try:
                    await self.middleware.call(
                        'failover.call_remote', 'system.general.ui_restart', [2],
                        {'raise_connect_error': False, 'timeout': 2, 'connect_timeout': 2}
                    )
                except Exception:
                    logger.error('Failed to restart UI on remote controller', exc_info=True)

            await self.middleware.call_hook('tn_connect.certificate.changed')

    @private
    async def initiate_cert_generation(self) -> None:
        logger.debug('Initiating cert generation steps for TNC')
        try:
            cert_details = await self.initiate_cert_generation_impl()
        except Exception:
            logger.error('Failed to complete certificate generation for TNC', exc_info=True)
            if (await self.call2(self.s.tn_connect.config)).enabled:
                await set_status(self.context, Status.CERT_GENERATION_FAILED.name)
        else:
            cert_id = await self.middleware.call(
                'datastore.insert',
                'system.certificate', {
                    'name': f'{TNC_CERT_PREFIX}{str(uuid.uuid4())[-5:]}',
                    'type': CERT_TYPE_EXISTING,
                    'certificate': cert_details['cert'],
                    'privatekey': cert_details['private_key'],
                    'renew_days': CERT_RENEW_DAYS,
                    'CSR': cert_details['csr'],
                }, {'prefix': 'cert_'}
            )
            await self.middleware.call('etc.generate', 'ssl')
            logger.debug('TNC certificate generated successfully')
            await set_status(
                self.context, Status.CERT_GENERATION_SUCCESS.name, {'certificate': cert_id},
            )
            await self.update_ui()

    @private
    async def renew_cert(self, bypass_renewal_check: bool = False) -> None:
        async with RENEW_LOCK:
            cert_renewal_id: str | None = None
            if not bypass_renewal_check:
                renewal_needed, cert_renewal_id = await self.call2(
                    self.s.tn_connect.acme.check_renewal_needed,
                )
                if not renewal_needed:
                    logger.debug('TNC certificate renewal not needed at this time')
                    return

            logger.debug('Initiating renewal of TNC certificate')
            await set_status(self.context, Status.CERT_RENEWAL_IN_PROGRESS.name)
            try:
                config = await self.call2(self.s.tn_connect.config)
                renewal_job = await self.call2(
                    self.s.tn_connect.acme.create_cert, config.certificate, cert_renewal_id,
                )
                await renewal_job.wait(raise_error=True)
            except Exception:
                logger.error('Failed to renew certificate for TNC', exc_info=True)
                if (await self.call2(self.s.tn_connect.config)).enabled:
                    await set_status(self.context, Status.CERT_RENEWAL_FAILURE.name)
            else:
                logger.debug('TNC certificate renewed successfully, updating database')
                # renewal_job.wait(raise_error=True) above guarantees a successful result.
                assert renewal_job.result is not None
                cert_details = renewal_job.result
                await self.middleware.call(
                    'datastore.update',
                    'system.certificate',
                    config.certificate,
                    {'certificate': cert_details['cert']},
                    {'prefix': 'cert_'},
                )
                await self.middleware.call('etc.generate', 'ssl')
                await set_status(self.context, Status.CERT_RENEWAL_SUCCESS.name)
                await self.update_ui(False)

    @private
    def check_renewal_needed(self) -> tuple[bool, str | None]:
        # checks if renewal is needed and returns a tuple i.e bool/str with former indicating if renewal is needed
        # and latter showing the cert id
        logger.debug('Checking renewal of TNC certificate is needed')
        config = self.call_sync2(self.s.tn_connect.config)
        if config.certificate is None:
            logger.debug('No TNC certificate configured, skipping renewal check')
            return False, None

        cert = self.middleware.call_sync2(
            self.s.certificate.get_instance, config.certificate,
        )
        expiring = cert.until is not None and (
            datetime.strptime(cert.until, '%a %b %d %H:%M:%S %Y') - utc_now()
        ).days < (cert.renew_days or 10)
        try:
            cert_pem = cert.certificate or ''
            cert_id = get_cert_id(cert_pem)
        except Exception:
            logger.error('Failed to parse TNC certificate to get its ID', exc_info=True)
            return expiring, None

        # acme_config returns a dict from truenas_connect_utils.acme — keep dict access
        try:
            acme_cfg = self.call_sync2(self.s.tn_connect.acme.config)
        except CallError as e:
            logger.error('Failed to fetch TNC ACME configuration when checking renewal: %r', str(e))
            return False, None
        if acme_cfg['error']:
            logger.error(
                'Failed to fetch TNC ACME configuration when checking renewal: %r', acme_cfg['error']
            )
            return False, None

        if cert.expired is True:
            return True, None

        renewal_info = fetch_renewal_info(acme_cfg['acme_details']['renewal_info'], cert_id)
        if renewal_info['error']:
            if renewal_info.get('status_code') in (400, 404) and cert.from_ is not None and (
                utc_now() - datetime.strptime(cert.from_, '%a %b %d %H:%M:%S %Y')
            ).days >= 7:
                # TNC moves accounts between CAs, and a CA that did not issue the cert answers 404 (LE, ZeroSSL)
                # or 400 (GTS).
                logger.warning(
                    'TNC certificate is unknown to the current ACME CA, renewing it now: %r', renewal_info['error']
                )
                return True, None
            logger.error('Failed to fetch renewal info for TNC certificate: %r', renewal_info['error'])
            return expiring, None

        start_time = renewal_info['suggested_window']['start']
        end_time = renewal_info['suggested_window']['end']

        logger.debug(
            'TNC renewal suggested window: %s to %s',
            start_time.strftime('%Y-%m-%d %H:%M:%S UTC'),
            end_time.strftime('%Y-%m-%d %H:%M:%S UTC')
        )

        # Check if current time is within the suggested renewal window
        current_time = datetime.now(timezone.utc)
        # We deliberately ignore end_time as per RFC 9773 Section 4.2
        within_window: bool = start_time <= current_time
        if within_window:
            logger.info(
                'Renewal needed: current time (%s) is past renewal start (%s)',
                current_time.strftime('%Y-%m-%d %H:%M:%S UTC'),
                start_time.strftime('%Y-%m-%d %H:%M:%S UTC')
            )
        else:
            time_until_renewal = start_time - current_time
            days = time_until_renewal.days
            hours = time_until_renewal.seconds // 3600
            logger.debug(
                'Renewal not needed: %d days and %d hours until renewal window opens at %s',
                days, hours, start_time.strftime('%Y-%m-%d %H:%M:%S UTC')
            )

        return within_window or expiring, cert_id

    @private
    async def initiate_cert_generation_impl(self) -> dict[str, Any]:
        cert_job = await self.call2(self.s.tn_connect.acme.create_cert)
        await cert_job.wait()
        if cert_job.error:
            raise CallError(cert_job.error)

        # cert_job.error checked above guarantees a result.
        assert cert_job.result is not None
        return cert_job.result

    @private
    @job(lock='tn_connect_cert_generation')
    async def create_cert(
        self, job: Job, cert_id: int | None = None, cert_renewal_id: str | None = None,
    ) -> dict[str, Any]:
        csr_details: dict[str, Any] | None = None
        if cert_id is not None:
            try:
                cert = await self.middleware.call2(self.s.certificate.get_instance, cert_id)
            except InstanceNotFound:
                # Cert no longer exists; fall through with csr_details=None.
                pass
            else:
                csr_details = {
                    'csr': cert.CSR,
                    'private_key': cert.privatekey.get_secret_value() if cert.privatekey is not None else None,
                }

        resp = await self.call2(self.s.tn_connect.hostname.register_update_ips, None, True)
        return await call_tnc(
            self.context, create_cert, await config_internal(self.context),
            resp['response'] or {}, csr_details, cert_renewal_id,
        )

    @private
    async def revoke_cert(self) -> None:
        tnc_config = await config_internal(self.context)
        if tnc_config['certificate'] is None:
            # If cert generation had failed, there won't be any cert to revoke
            logger.debug('No TNC certificate configured, skipping revocation')
            return

        certificate = await self.middleware.call2(
            self.s.certificate.get_instance, tnc_config['certificate'],
        )
        # The user may be disabling TNC after removing the system in the TNC UI. A 401 here must not
        # trigger the auto-unset path and its alert, so this bypasses tn_connect.acme.config.
        try:
            acme_config = await call_tnc(
                self.context, acme_config_from_tnc, tnc_config, handle_tnc_deregistration=False,
            )
        except CallError as e:
            self.logger.error(
                'Failed to fetch TNC ACME configuration when trying to revoke TNC certificate: %r', str(e)
            )
            return
        if acme_config['error']:
            self.logger.error(
                'Failed to fetch TNC ACME configuration when trying to revoke TNC certificate: %r',
                acme_config['error']
            )
            return

        try:
            cert_pem = certificate.certificate or ''
            await self.call2(
                self.s.acme.protocol.revoke_certificate, acme_config['acme_details'], cert_pem,
            )
        except CallError:
            logger.error('Failed to revoke TNC certificate', exc_info=True)


async def check_status(middleware: Middleware) -> None:
    if not await middleware.call('failover.is_single_master_node'):
        return

    await middleware.call2(middleware.services.tn_connect.state_check)


async def _event_system_ready(middleware: Middleware, event_type: str, args: dict[str, Any]) -> None:
    if not await middleware.call('system.is_ha_capable'):
        # For HA systems, failover logic will handle this
        await check_status(middleware)
