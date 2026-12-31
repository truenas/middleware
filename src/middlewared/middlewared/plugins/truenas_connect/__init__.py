from __future__ import annotations

from typing import TYPE_CHECKING, Any

from middlewared.api import Event, api_method
from middlewared.api.current import (
    TrueNASConnectConfigChangedEvent,
    TrueNASConnectEnrolledKey,
    TrueNASConnectEnrolledKeysArgs,
    TrueNASConnectEnrolledKeysChangedEvent,
    TrueNASConnectEnrolledKeysResult,
    TrueNASConnectEnrollKey,
    TrueNASConnectEnrollKeyArgs,
    TrueNASConnectEnrollKeyResponse,
    TrueNASConnectEnrollKeyResult,
    TrueNASConnectEntry,
    TrueNASConnectGenerateClaimTokenArgs,
    TrueNASConnectGenerateClaimTokenResult,
    TrueNASConnectGetRegistrationUriArgs,
    TrueNASConnectGetRegistrationUriResult,
    TrueNASConnectIpsWithHostnamesArgs,
    TrueNASConnectIpsWithHostnamesResult,
    TrueNASConnectRevokeKeyArgs,
    TrueNASConnectRevokeKeyResult,
    TrueNASConnectSign,
    TrueNASConnectSignArgs,
    TrueNASConnectSignResponse,
    TrueNASConnectSignResult,
    TrueNASConnectUpdate,
    TrueNASConnectUpdateArgs,
    TrueNASConnectUpdateResult,
)
from middlewared.service import GenericConfigService, job, private

from .acme import TNCACMEService, _event_system_ready, check_status
from .cert_attachment import TNCCertificateAttachment
from .config import TrueNASConnectConfigServicePart
from .connectd import (
    NETWORK_ACTIVITY,
    ConnectdRenderData,
    connectd_check_denied_impl,
    connectd_render_data_impl,
    connectd_sync_impl,
    on_tnc_config_change,
)
from .enrolled_keys import (
    enroll_key_impl,
    enrolled_keys_impl,
    remote_login_error_impl,
    revoke_all_keys_impl,
    revoke_key_impl,
    revoke_user_keys_impl,
    user_updated_impl,
)
from .finalize_registration import finalize_registration_impl
from .heartbeat import heartbeat_start_impl
from .hostname import TNCHostnameService, ips_with_hostnames_impl, on_general_config_update, update_ips
from .internal import handle_tnc_deregistration
from .post_install import post_install_process_impl
from .private_models import (
    TrueNASConnectUpdateEnvironment,
    TrueNASConnectUpdateEnvironmentArgs,
    TrueNASConnectUpdateEnvironmentResult,
)
from .register import generate_claim_token_impl, get_registration_uri_impl
from .state import state_check_impl
from .system_key import sign_impl

if TYPE_CHECKING:
    from middlewared.api.base.server.app import App
    from middlewared.job import Job
    from middlewared.main import Middleware


__all__ = ('TrueNASConnectService',)


class TrueNASConnectService(GenericConfigService[TrueNASConnectEntry]):

    class Config:
        cli_private = True
        namespace = 'tn_connect'
        entry = TrueNASConnectEntry
        role_prefix = 'TRUENAS_CONNECT'
        generic = True
        events = [
            Event(
                name='tn_connect.config',
                description='Sent on TrueNAS Connect configuration changes',
                roles=['TRUENAS_CONNECT_READ', 'TRUENAS_CONNECTD'],
                models={'CHANGED': TrueNASConnectConfigChangedEvent},
            ),
            Event(
                name='tn_connect.enrolled_keys',
                description='Sent when a remote access client key is enrolled or revoked',
                roles=['TRUENAS_CONNECT_READ', 'TRUENAS_CONNECTD'],
                models={'CHANGED': TrueNASConnectEnrolledKeysChangedEvent},
            ),
        ]

    def __init__(self, middleware: Middleware) -> None:
        super().__init__(middleware)
        self.acme = TNCACMEService(middleware)
        self.hostname = TNCHostnameService(middleware)
        self._svc_part = TrueNASConnectConfigServicePart(self.context)

    @api_method(
        TrueNASConnectUpdateArgs, TrueNASConnectUpdateResult,
        audit='TrueNAS Connect: Updating configuration', check_annotations=True,
    )
    async def do_update(self, data: TrueNASConnectUpdate) -> TrueNASConnectEntry:
        """Update TrueNAS Connect configuration."""
        return await self._svc_part.do_update(data)

    @api_method(
        TrueNASConnectGenerateClaimTokenArgs, TrueNASConnectGenerateClaimTokenResult,
        roles=['TRUENAS_CONNECT_WRITE'],
        audit='TrueNAS Connect: Generating claim token',
        check_annotations=True,
    )
    async def generate_claim_token(self) -> str:
        """
        Generate a claim token for TrueNAS Connect.

        This is used to claim the system with TrueNAS Connect. When this endpoint will be called, a token will
        be generated which will be used to assist with initial setup with truenas connect.
        """
        return await generate_claim_token_impl(self.context)

    @api_method(
        TrueNASConnectGetRegistrationUriArgs, TrueNASConnectGetRegistrationUriResult,
        roles=['TRUENAS_CONNECT_READ'], check_annotations=True,
    )
    async def get_registration_uri(self) -> str:
        """
        Return the registration URI for TrueNAS Connect.

        Before this endpoint is called, tn_connect must be enabled and a claim token must be generated - based
        off which this endpoint will return the registration URI for TrueNAS Connect.
        """
        return await get_registration_uri_impl(self.context)

    @api_method(
        TrueNASConnectIpsWithHostnamesArgs, TrueNASConnectIpsWithHostnamesResult,
        roles=['TRUENAS_CONNECT_READ'], check_annotations=True,
    )
    async def ips_with_hostnames(self) -> dict[str, str]:
        """Returns current mapping of ips configured with truenas connect against their hostnames."""
        return await ips_with_hostnames_impl(self.context)

    @api_method(
        TrueNASConnectEnrolledKeysArgs, TrueNASConnectEnrolledKeysResult,
        authorization_required=False, pass_app=True, check_annotations=True,
    )
    async def enrolled_keys(self, app: App) -> list[TrueNASConnectEnrolledKey]:
        """
        Client keys that may open remote access sessions.

        Users without the ``TRUENAS_CONNECT_READ`` role only see the keys of their own account.
        """
        return await enrolled_keys_impl(self.context, app)

    @api_method(
        TrueNASConnectEnrollKeyArgs, TrueNASConnectEnrollKeyResult,
        authorization_required=False, pass_app=True, check_annotations=True,
        audit='TrueNAS Connect: Enroll client key', audit_extended=lambda data: data['name'],
    )
    async def enroll_key(self, app: App, data: TrueNASConnectEnrollKey) -> TrueNASConnectEnrollKeyResponse:
        """
        Allow a client to open remote access sessions with its key.

        Every user may enroll keys for their own account. Another account requires the ``TRUENAS_CONNECT_WRITE`` role.
        The client still has to log in to the account in each session. This can't be called over a remote access
        session.
        """
        return await enroll_key_impl(self.context, app, data)

    @api_method(
        TrueNASConnectRevokeKeyArgs, TrueNASConnectRevokeKeyResult,
        authorization_required=False, pass_app=True, check_annotations=True,
        audit='TrueNAS Connect: Revoke client key', audit_extended=lambda key_id: key_id,
    )
    async def revoke_key(self, app: App, key_id: str) -> None:
        """
        Remove a client key and close its remote access sessions.

        Users without the ``TRUENAS_CONNECT_WRITE`` role can only revoke the keys of their own account.
        """
        await revoke_key_impl(self.context, app, key_id)

    @api_method(
        TrueNASConnectSignArgs, TrueNASConnectSignResult,
        roles=['TRUENAS_CONNECTD'], cli_private=True, check_annotations=True,
        audit='TrueNAS Connect: Sign remote access message',
    )
    async def sign(self, data: TrueNASConnectSign) -> TrueNASConnectSignResponse:
        """
        Sign a message of truenas-connectd with the system key.

        Only for truenas-connectd. Anything but this system's ``hello`` and ``link.answer`` messages is refused.
        """
        return await sign_impl(self.context, data.payload)

    @api_method(
        TrueNASConnectUpdateEnvironmentArgs, TrueNASConnectUpdateEnvironmentResult,
        private=True, check_annotations=True,
    )
    async def update_environment(self, data: TrueNASConnectUpdateEnvironment) -> TrueNASConnectEntry:
        return await self._svc_part.update_environment(data)

    @private
    async def revoke_user_keys(self, uid: int) -> None:
        return await revoke_user_keys_impl(self.context, uid)

    @private
    async def user_updated(self, uid: int) -> None:
        return await user_updated_impl(self.context, uid)

    @private
    async def revoke_all_keys(self) -> None:
        return await revoke_all_keys_impl(self.context)

    @private
    async def remote_login_error(self, key_id: str, username: str | None) -> str | None:
        return await remote_login_error_impl(self.context, key_id, username)

    @private
    async def post_install_process(self, post_install_config: dict[str, Any] | None) -> None:
        return await post_install_process_impl(self.context, post_install_config)

    @private
    async def state_check(self, restart_ui: bool = False) -> None:
        return await state_check_impl(self.context, restart_ui)

    @private
    async def heartbeat_start(self) -> None:
        return await heartbeat_start_impl(self.context)

    @private
    async def handle_deregistration(self) -> None:
        return await handle_tnc_deregistration(self.context)

    @private
    async def connectd_render_data(self) -> ConnectdRenderData | None:
        return await connectd_render_data_impl(self.context)

    @private
    async def connectd_sync(self) -> None:
        return await connectd_sync_impl(self.context)

    @private
    async def connectd_check_denied(self) -> None:
        return await connectd_check_denied_impl(self.context)

    @private
    @job(lock='tnc_finalize_registration')
    async def finalize_registration(self, job: Job) -> None:
        return await finalize_registration_impl(self.context)


async def setup(middleware: Middleware) -> None:
    # `config` methods are generated with only their service's read role.
    for method in ('network.configuration.config', 'tn_connect.config'):
        middleware.role_manager.add_roles_to_method(method, ['TRUENAS_CONNECTD'])

    await middleware.call2(
        middleware.services.network.general.register_activity, NETWORK_ACTIVITY, 'TrueNAS Connect remote access'
    )
    middleware.event_subscribe('system.ready', _event_system_ready)
    middleware.event_subscribe('ipaddress.change', update_ips)
    middleware.register_hook('system.general.post_update', on_general_config_update)
    # truenas-connectd follows TrueNAS Connect's configuration.
    middleware.event_subscribe('tn_connect.config', on_tnc_config_change)
    await middleware.call2(
        middleware.services.certificate.register_attachment_delegate,
        TNCCertificateAttachment(middleware),
    )
    if await middleware.call('system.ready'):
        await check_status(middleware)
