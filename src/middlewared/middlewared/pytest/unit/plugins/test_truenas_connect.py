import asyncio
from datetime import date, timedelta
import importlib
import pathlib
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from truenas_connect_utils.exceptions import UnauthorizedError
from truenas_connect_utils.status import Status
from truenas_pylicensed import LicenseType

import middlewared.api
from middlewared.api.base import validate
from middlewared.api.base.handler.result import serialize_result
from middlewared.api.base.validation import MAX_LENGTH
from middlewared.api.current import InterfaceIPInUseItem, TrueNASConnectEntry, TrueNASConnectUpdate
from middlewared.plugins.auth.sessions import close_connectd_connections_impl
from middlewared.plugins.truenas_connect import enrolled_keys
from middlewared.plugins.truenas_connect.acme import TNCACMEService
from middlewared.plugins.truenas_connect.config import TrueNASConnectConfigServicePart
from middlewared.plugins.truenas_connect.hostname import TNCHostnameService
from middlewared.plugins.truenas_connect.post_install import post_install_process_impl
from middlewared.plugins.truenas_connect.utils import CONFIGURED_TNC_STATES, TNC_IPS_CACHE_KEY
from middlewared.service import CallError, ValidationErrors
from middlewared.utils.license import FeatureInfo, LicenseInfo, LicenseOrigin
from middlewared.utils.time_utils import utc_now


def make_tnc_entry(**overrides: Any) -> TrueNASConnectEntry:
    """Build a fully-populated TrueNASConnectEntry for tests, allowing per-field overrides."""
    defaults: dict[str, Any] = dict(
        id=1,
        enabled=True,
        registration_details={},
        status='CONFIGURED',
        status_reason='Configured',
        certificate=None,
        account_service_base_url='https://account.example/',
        leca_service_base_url='https://leca.example/',
        tnc_base_url='https://tnc.example/',
        heartbeat_url='https://hb.example/',
        api_base_url='https://api.example/',
        allowed_origins=[],
        tier=None,
        last_heartbeat_failure_datetime=None,
        remote_access_enabled=False,
        system_public_key=None,
    )
    return validate(TrueNASConnectEntry, (defaults | overrides))


@pytest.fixture
def mock_context():
    """Create a mock ServiceContext-shaped object suitable for plain-function helpers."""
    ctx = MagicMock()
    ctx.middleware = MagicMock()
    ctx.middleware.call = AsyncMock()
    ctx.call2 = AsyncMock()
    return ctx


class TestTNCGetEffectiveIps:
    """Test get_effective_ips logic that derives IPs from system.general.config.

    get_effective_ips is now a plain function in internal.py — tests invoke it directly
    with a mocked ServiceContext.
    """

    @pytest.mark.asyncio
    async def test_wildcard_ipv4(self, mock_context):
        """When ui_address is 0.0.0.0, resolve to all IPv4 addresses via ip_in_use."""
        from middlewared.plugins.truenas_connect.internal import get_effective_ips

        async def mock_call2(f, *args, **kwargs):
            if f is mock_context.s.interface.ip_in_use:
                opts = args[0]
                assert opts.ipv4 is True
                assert opts.ipv6 is False
                assert opts.static is False
                assert opts.loopback is False
                assert opts.any is False
                return [
                    InterfaceIPInUseItem(type='INET', address='192.168.1.10', netmask=24),
                    InterfaceIPInUseItem(type='INET', address='10.0.0.10', netmask=8),
                ]
            return MagicMock(ui_address=['0.0.0.0'], ui_v6address=['2001:db8::1'])

        mock_context.call2 = AsyncMock(side_effect=mock_call2)
        result = await get_effective_ips(mock_context)
        assert set(result) == {'192.168.1.10', '10.0.0.10', '2001:db8::1'}

    @pytest.mark.asyncio
    async def test_wildcard_ipv6(self, mock_context):
        """When ui_v6address is ::, resolve to all non-link-local IPv6 addresses."""
        from middlewared.plugins.truenas_connect.internal import get_effective_ips

        async def mock_call2(f, *args, **kwargs):
            if f is mock_context.s.interface.ip_in_use:
                opts = args[0]
                assert opts.ipv4 is False
                assert opts.ipv6 is True
                assert opts.ipv6_link_local is False
                assert opts.static is False
                return [
                    InterfaceIPInUseItem(type='INET6', address='2001:db8::1', netmask=64),
                    InterfaceIPInUseItem(type='INET6', address='2001:db8::2', netmask=64),
                ]
            return MagicMock(ui_address=['192.168.1.10'], ui_v6address=['::'])

        mock_context.call2 = AsyncMock(side_effect=mock_call2)
        result = await get_effective_ips(mock_context)
        assert set(result) == {'192.168.1.10', '2001:db8::1', '2001:db8::2'}

    @pytest.mark.asyncio
    async def test_both_wildcards(self, mock_context):
        """When both ui_address and ui_v6address are wildcards, resolve both families."""
        from middlewared.plugins.truenas_connect.internal import get_effective_ips

        call_count = {'ipv4': 0, 'ipv6': 0}

        async def mock_call2(f, *args, **kwargs):
            if f is mock_context.s.interface.ip_in_use:
                opts = args[0]
                if opts.ipv4:
                    call_count['ipv4'] += 1
                    return [InterfaceIPInUseItem(type='INET', address='192.168.1.10', netmask=24)]
                else:
                    call_count['ipv6'] += 1
                    return [InterfaceIPInUseItem(type='INET6', address='2001:db8::1', netmask=64)]
            return MagicMock(ui_address=['0.0.0.0'], ui_v6address=['::'])

        mock_context.call2 = AsyncMock(side_effect=mock_call2)
        result = await get_effective_ips(mock_context)
        assert set(result) == {'192.168.1.10', '2001:db8::1'}
        assert call_count['ipv4'] == 1
        assert call_count['ipv6'] == 1

    @pytest.mark.asyncio
    async def test_specific_ips(self, mock_context):
        """When specific IPs are given, return them directly without ip_in_use lookups."""
        from middlewared.plugins.truenas_connect.internal import get_effective_ips

        async def mock_call2(f, *args, **kwargs):
            if f is mock_context.s.interface.ip_in_use:
                raise ValueError('Unexpected')
            return MagicMock(ui_address=['192.168.1.10'], ui_v6address=['2001:db8::1'])

        mock_context.call2 = AsyncMock(side_effect=mock_call2)
        result = await get_effective_ips(mock_context)
        assert result == ['192.168.1.10', '2001:db8::1']

    @pytest.mark.asyncio
    async def test_mixed_wildcard_v4_specific_v6(self, mock_context):
        """Mixing wildcard IPv4 and specific IPv6 should still resolve correctly."""
        from middlewared.plugins.truenas_connect.internal import get_effective_ips

        async def mock_call2(f, *args, **kwargs):
            if f is mock_context.s.interface.ip_in_use:
                opts = args[0]
                assert opts.ipv4 is True
                assert opts.ipv6 is False
                return [
                    InterfaceIPInUseItem(type='INET', address='10.0.0.5', netmask=8),
                    InterfaceIPInUseItem(type='INET', address='172.16.0.1', netmask=12),
                ]
            return MagicMock(ui_address=['0.0.0.0'], ui_v6address=['2001:db8::1'])

        mock_context.call2 = AsyncMock(side_effect=mock_call2)
        result = await get_effective_ips(mock_context)
        assert set(result) == {'10.0.0.5', '172.16.0.1', '2001:db8::1'}

    @pytest.mark.asyncio
    async def test_wildcard_resolves_to_empty(self, mock_context):
        """When wildcard resolves to no IPs, the result is empty."""
        from middlewared.plugins.truenas_connect.internal import get_effective_ips

        async def mock_call2(f, *args, **kwargs):
            if f is mock_context.s.interface.ip_in_use:
                return []
            return MagicMock(ui_address=['0.0.0.0'], ui_v6address=['2001:db8::1'])

        mock_context.call2 = AsyncMock(side_effect=mock_call2)
        result = await get_effective_ips(mock_context)
        assert result == ['2001:db8::1']


class TestTNCValidation:
    """Test TNC config validation logic.

    Validation lives on TrueNASConnectConfigServicePart._validate after the typesafe
    conversion. Tests build a TrueNASConnectEntry and call _validate directly.
    """

    @pytest.fixture
    def part(self):
        ctx = MagicMock()
        ctx.middleware = MagicMock()
        ctx.middleware.call = AsyncMock()
        ctx.logger = MagicMock()
        return TrueNASConnectConfigServicePart(ctx)

    @pytest.mark.asyncio
    async def test_validate_ha_requires_vips(self, part):
        """On HA systems, enabling TNC requires VIPs to exist."""
        async def mock_call(method, *args, **kwargs):
            if method == 'system.is_ha_capable':
                return True
            raise ValueError(f'Unexpected: {method}')

        async def mock_call2(f, *args, **kwargs):
            if f is part.middleware.services.interface.query:
                return [MagicMock(failover_virtual_aliases=[])]
            raise ValueError(f'Unexpected: {f}')

        part.middleware.call = AsyncMock(side_effect=mock_call)
        part.middleware.call2 = AsyncMock(side_effect=mock_call2)

        with pytest.raises(ValidationErrors) as exc_info:
            await part._validate(make_tnc_entry(enabled=True))

        assert 'HA systems must be in a healthy state' in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_validate_non_ha_requires_effective_ips(self, part):
        """On non-HA systems, enabling TNC requires at least one effective IP."""
        async def mock_call(method, *args, **kwargs):
            if method == 'system.is_ha_capable':
                return False
            raise ValueError(f'Unexpected: {method}')

        async def mock_call2(f, *args, **kwargs):
            if f is part.middleware.services.interface.ip_in_use:
                return []
            return MagicMock(ui_address=['0.0.0.0'], ui_v6address=['::'])

        part.middleware.call = AsyncMock(side_effect=mock_call)
        part.middleware.call2 = AsyncMock(side_effect=mock_call2)

        with pytest.raises(ValidationErrors) as exc_info:
            await part._validate(make_tnc_entry(enabled=True))

        assert 'at least one IP address' in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_validate_passes_with_effective_ips(self, part):
        """Validation passes when effective IPs are available."""
        async def mock_call(method, *args, **kwargs):
            if method == 'system.is_ha_capable':
                return False
            raise ValueError(f'Unexpected: {method}')

        async def mock_call2(f, *args, **kwargs):
            if f is part.middleware.services.interface.ip_in_use:
                return [InterfaceIPInUseItem(type='INET6', address='2001:db8::1', netmask=64)]
            return MagicMock(ui_address=['192.168.1.10'], ui_v6address=['::'])

        part.middleware.call = AsyncMock(side_effect=mock_call)
        part.middleware.call2 = AsyncMock(side_effect=mock_call2)
        # Should not raise
        await part._validate(make_tnc_entry(enabled=True))

    @pytest.mark.asyncio
    async def test_validate_skips_when_disabled(self, part):
        """No IP validation when TNC is being disabled."""
        part.middleware.call = AsyncMock()
        # Should not raise regardless of IP state
        await part._validate(make_tnc_entry(enabled=False))


class TestTNCHostnameService:
    """Test hostname service updates.

    After conversion, the cross-sub-service helpers (config_internal, get_effective_ips,
    ha_vips) are plain functions imported into hostname.py. Tests patch them at the
    hostname module path so the in-process call resolves to the mock.
    `tn_connect.config` is reached via self.call2, so we mock `service.middleware.call2`.
    """

    @pytest.mark.asyncio
    async def test_register_update_ips_uses_effective_ips(self):
        """register_update_ips calls get_effective_ips when no IPs provided."""
        service = TNCHostnameService(MagicMock())

        async def mock_middleware_call(method, *args, **kwargs):
            if method == 'system.is_ha_capable':
                return False
            return None

        service.middleware.call = AsyncMock(side_effect=mock_middleware_call)

        with patch(
            'middlewared.plugins.truenas_connect.hostname.config_internal',
            new_callable=AsyncMock, return_value={'jwt_token': 'test_token'},
        ), patch(
            'middlewared.plugins.truenas_connect.hostname.get_effective_ips',
            new_callable=AsyncMock, return_value=['192.168.1.10', '2001:db8::1'],
        ), patch(
            'middlewared.plugins.truenas_connect.hostname.register_update_ips',
            new_callable=AsyncMock,
        ) as mock_register:
            mock_register.return_value = {'error': None, 'response': {}, 'status_code': 200}
            await service.register_update_ips()

            mock_register.assert_called_once()
            called_ips = mock_register.call_args[0][1]
            assert set(called_ips) == {'192.168.1.10', '2001:db8::1'}

    @pytest.mark.asyncio
    async def test_register_update_ips_with_explicit_ips(self):
        """register_update_ips uses provided IPs when specified."""
        service = TNCHostnameService(MagicMock())

        async def mock_middleware_call(method, *args, **kwargs):
            if method == 'system.is_ha_capable':
                return False
            return None

        service.middleware.call = AsyncMock(side_effect=mock_middleware_call)

        with patch(
            'middlewared.plugins.truenas_connect.hostname.config_internal',
            new_callable=AsyncMock, return_value={'jwt_token': 'test_token'},
        ), patch(
            'middlewared.plugins.truenas_connect.hostname.register_update_ips',
            new_callable=AsyncMock,
        ) as mock_register:
            mock_register.return_value = {'error': None, 'response': {}, 'status_code': 200}
            explicit_ips = ['1.2.3.4', '5.6.7.8']
            await service.register_update_ips(explicit_ips)

            mock_register.assert_called_once()
            called_ips = mock_register.call_args[0][1]
            assert called_ips == explicit_ips

    @pytest.mark.asyncio
    async def test_register_update_ips_ha_prepends_vips(self):
        """HA systems prepend VIPs to the IP list."""
        service = TNCHostnameService(MagicMock())

        async def mock_middleware_call(method, *args, **kwargs):
            if method == 'system.is_ha_capable':
                return True
            return None

        service.middleware.call = AsyncMock(side_effect=mock_middleware_call)

        with patch(
            'middlewared.plugins.truenas_connect.hostname.config_internal',
            new_callable=AsyncMock, return_value={'jwt_token': 'test_token'},
        ), patch(
            'middlewared.plugins.truenas_connect.hostname.get_effective_ips',
            new_callable=AsyncMock, return_value=['192.168.1.10'],
        ), patch(
            'middlewared.plugins.truenas_connect.hostname.ha_vips',
            new_callable=AsyncMock, return_value=['10.0.0.100'],
        ), patch(
            'middlewared.plugins.truenas_connect.hostname.register_update_ips',
            new_callable=AsyncMock,
        ) as mock_register:
            mock_register.return_value = {'error': None, 'response': {}, 'status_code': 200}
            await service.register_update_ips()

            called_ips = mock_register.call_args[0][1]
            # VIPs should be first
            assert called_ips == ['10.0.0.100', '192.168.1.10']

    def _hostname_details_store(self, service, initial):
        store = dict(initial)

        async def mock_call2(f, *args, **kwargs):
            if f is service.middleware.services.keyvalue.get:
                return dict(store)
            elif f is service.middleware.services.keyvalue.set:
                store.clear()
                store.update(args[1])
                return None
            raise ValueError(f'Unexpected: {f}')

        service.middleware.call2 = AsyncMock(side_effect=mock_call2)
        service.middleware.call_hook = AsyncMock()
        return store

    @pytest.mark.asyncio
    async def test_register_update_ips_stores_returned_details(self):
        """The hostname details from the update response get persisted and consumers notified."""
        service = TNCHostnameService(MagicMock())
        store = self._hostname_details_store(service, {})

        async def mock_middleware_call(method, *args, **kwargs):
            if method == 'system.is_ha_capable':
                return False
            return None

        service.middleware.call = AsyncMock(side_effect=mock_middleware_call)

        with patch(
            'middlewared.plugins.truenas_connect.hostname.config_internal',
            new_callable=AsyncMock, return_value={'jwt_token': 'test_token'},
        ), patch(
            'middlewared.plugins.truenas_connect.hostname.get_effective_ips',
            new_callable=AsyncMock, return_value=['1.2.3.4'],
        ), patch(
            'middlewared.plugins.truenas_connect.hostname.register_update_ips',
            new_callable=AsyncMock,
            return_value={'error': None, 'response': {'nas.acc.truenas.direct': '1.2.3.4'}, 'status_code': 200},
        ):
            await service.register_update_ips()

        assert store == {'nas.acc.truenas.direct': '1.2.3.4'}
        service.middleware.call_hook.assert_called_once_with('tn_connect.hostname.updated')

    @pytest.mark.asyncio
    async def test_register_update_ips_401_deregisters(self):
        service = TNCHostnameService(MagicMock())
        service.middleware.call = AsyncMock(return_value=False)
        service.middleware.call2 = AsyncMock(return_value=None)

        with patch(
            'middlewared.plugins.truenas_connect.hostname.config_internal',
            new_callable=AsyncMock, return_value={'jwt_token': 'test_token'},
        ), patch(
            'middlewared.plugins.truenas_connect.hostname.register_update_ips', new_callable=AsyncMock,
            side_effect=UnauthorizedError('TrueNAS Connect rejected the system token while updating the hostname ips'),
        ):
            with pytest.raises(CallError, match='rejected the system token'):
                await service.register_update_ips(['1.2.3.4'])

        assert [c.args[0] for c in service.middleware.call2.await_args_list] == [
            service.s.tn_connect.handle_deregistration,
        ]

    @pytest.mark.asyncio
    async def test_config_401_deregisters(self):
        service = TNCHostnameService(MagicMock())
        service.middleware.call2 = AsyncMock(return_value=None)

        with patch(
            'middlewared.plugins.truenas_connect.hostname.config_internal',
            new_callable=AsyncMock, return_value={'jwt_token': 'test_token'},
        ), patch(
            'middlewared.plugins.truenas_connect.hostname.hostname_config', new_callable=AsyncMock,
            side_effect=UnauthorizedError('TrueNAS Connect rejected the system token while fetching the hostname'),
        ):
            config = await service.config()

        assert config['error'] == 'TrueNAS Connect rejected the system token while fetching the hostname'
        assert config['hostname_configured'] is False
        assert [c.args[0] for c in service.middleware.call2.await_args_list] == [
            service.s.tn_connect.handle_deregistration,
        ]

    @pytest.mark.asyncio
    async def test_store_details_skips_unchanged_details(self):
        """Unchanged details must not trigger a reload of the consumers."""
        service = TNCHostnameService(MagicMock())
        details = {'nas.acc.truenas.direct': '1.2.3.4'}
        self._hostname_details_store(service, details)

        await service.store_details(details)

        service.middleware.call_hook.assert_not_called()

    @pytest.mark.asyncio
    async def test_sync_ips_skips_when_no_wildcards(self):
        """Network events are ignored when system.general has only specific IPs."""
        service = TNCHostnameService(MagicMock())
        service.config = AsyncMock()

        async def mock_call2(f, *args, **kwargs):
            if f is service.middleware.services.tn_connect.config:
                return make_tnc_entry(status='CONFIGURED')
            elif f is service.middleware.services.system.general.config:
                return MagicMock(ui_address=['192.168.1.10'], ui_v6address=['2001:db8::1'])
            raise ValueError(f'Unexpected: {f}')

        service.middleware.call2 = AsyncMock(side_effect=mock_call2)

        async def mock_middleware_call(method, *args, **kwargs):
            if method == 'failover.is_single_master_node':
                return True
            raise ValueError(f'Unexpected: {method}')

        service.middleware.call = AsyncMock(side_effect=mock_middleware_call)

        with patch(
            'middlewared.plugins.truenas_connect.hostname.get_effective_ips',
            new_callable=AsyncMock,
            side_effect=AssertionError('get_effective_ips should not be called'),
        ):
            # With event_details, should skip when no wildcards
            await service.sync_ips(event_details={'type': 'ipaddress.change', 'iface': 'ens3'})

    @pytest.mark.asyncio
    async def test_sync_ips_proceeds_with_wildcards(self):
        """Network events trigger sync when wildcards are configured."""
        service = TNCHostnameService(MagicMock())
        service.config = AsyncMock(return_value={})
        service.register_update_ips = AsyncMock(return_value={'error': None})

        async def mock_call2(f, *args, **kwargs):
            if f is service.middleware.services.tn_connect.config:
                return make_tnc_entry(status='CONFIGURED')
            elif f is service.middleware.services.system.general.config:
                return MagicMock(ui_address=['0.0.0.0'], ui_v6address=['::'])
            raise ValueError(f'Unexpected: {f}')

        service.middleware.call2 = AsyncMock(side_effect=mock_call2)
        service.middleware.call_hook = AsyncMock()

        async def mock_middleware_call(method, *args, **kwargs):
            if method == 'failover.is_single_master_node':
                return True
            elif method == 'cache.get':
                raise KeyError('miss')
            elif method == 'cache.put':
                return None
            raise ValueError(f'Unexpected: {method}')

        service.middleware.call = AsyncMock(side_effect=mock_middleware_call)

        with patch(
            'middlewared.plugins.truenas_connect.hostname.get_effective_ips',
            new_callable=AsyncMock, return_value=['192.168.1.10', '2001:db8::1'],
        ):
            await service.sync_ips(event_details={'type': 'ipaddress.change', 'iface': 'ens3'})

        service.register_update_ips.assert_called_once()

    @pytest.mark.asyncio
    async def test_sync_ips_skips_when_cached(self):
        """Sync is skipped when cached IPs match current IPs."""
        service = TNCHostnameService(MagicMock())
        service.config = AsyncMock()
        service.register_update_ips = AsyncMock(
            side_effect=AssertionError('Should not sync when cached IPs match'),
        )
        service.middleware.call2 = AsyncMock(return_value=make_tnc_entry(status='CONFIGURED'))

        async def mock_middleware_call(method, *args, **kwargs):
            if method == 'failover.is_single_master_node':
                return True
            elif method == 'cache.get':
                return ['192.168.1.10']
            return None

        service.middleware.call = AsyncMock(side_effect=mock_middleware_call)

        with patch(
            'middlewared.plugins.truenas_connect.hostname.get_effective_ips',
            new_callable=AsyncMock, return_value=['192.168.1.10'],
        ):
            # No event_details = no wildcard check, goes straight to resolve + cache compare
            await service.sync_ips()

    @pytest.mark.asyncio
    async def test_sync_ips_empty_effective_ips_skips_http(self):
        """sync_ips skips HTTP call when effective IPs are empty."""
        service = TNCHostnameService(MagicMock())
        service.config = AsyncMock()
        service.register_update_ips = AsyncMock(
            side_effect=AssertionError('Should not call register when IPs are empty'),
        )
        service.middleware.call_hook = AsyncMock()
        service.middleware.call2 = AsyncMock(return_value=make_tnc_entry(status='CONFIGURED'))

        cache_put_args = None

        async def mock_middleware_call(method, *args, **kwargs):
            nonlocal cache_put_args
            if method == 'failover.is_single_master_node':
                return True
            elif method == 'cache.get':
                raise KeyError('miss')
            elif method == 'cache.put':
                cache_put_args = args
                return None
            return None

        service.middleware.call = AsyncMock(side_effect=mock_middleware_call)

        with patch(
            'middlewared.plugins.truenas_connect.hostname.get_effective_ips',
            new_callable=AsyncMock, return_value=[],
        ):
            await service.sync_ips()

        assert cache_put_args is not None
        assert cache_put_args[0] == TNC_IPS_CACHE_KEY
        assert cache_put_args[1] == []
        service.middleware.call_hook.assert_not_called()


class _HeartbeatLoopReached(Exception):
    """Raised by the patched heartbeat request so tests can prove the start guard was passed."""


async def _run_heartbeat(status: str, creds: dict | None):
    """Drive heartbeat_start_impl just past its start guard.

    Everything between the guard and the first request is patched out; the request itself raises
    _HeartbeatLoopReached. So: guard rejected -> CallError; guard passed -> _HeartbeatLoopReached.
    """
    from middlewared.plugins.truenas_connect import heartbeat as hb

    ctx = MagicMock()
    ctx.middleware = MagicMock()
    ctx.middleware.call = AsyncMock(return_value='25.10.0')

    with patch.object(hb, 'config_internal', new=AsyncMock(return_value={'status': status, 'id': 1})), \
            patch.object(hb, 'get_account_id_and_system_id', return_value=creds), \
            patch.object(hb, 'get_heartbeat_url', return_value='http://hb/{system_id}/{version}'), \
            patch.object(hb, 'parse_version_string', return_value='25.10'), \
            patch.object(hb, '_build_payload', new=AsyncMock(return_value={})), \
            patch.object(hb, '_heartbeat_request', new=AsyncMock(side_effect=_HeartbeatLoopReached())):
        await hb.heartbeat_start_impl(ctx)


@pytest.mark.parametrize('status', [
    Status.CONFIGURED.name,
    Status.CERT_RENEWAL_IN_PROGRESS.name,
    Status.CERT_RENEWAL_SUCCESS.name,
    Status.CERT_RENEWAL_FAILURE.name,
])
@pytest.mark.asyncio
async def test_heartbeat_guard_passes_for_configured_states(status):
    """With valid creds, the heartbeat enters its loop (does not raise the guard CallError)."""
    creds = {'account_id': 'a', 'system_id': 's'}
    with pytest.raises(_HeartbeatLoopReached):
        await _run_heartbeat(status, creds)


@pytest.mark.asyncio
async def test_heartbeat_guard_rejects_unconfigured_state():
    """A non-configured status is rejected before any request is made."""
    creds = {'account_id': 'a', 'system_id': 's'}
    with pytest.raises(CallError):
        await _run_heartbeat(Status.REGISTRATION_FINALIZATION_FAILED.name, creds)


@pytest.mark.asyncio
async def test_heartbeat_guard_rejects_when_no_creds():
    """Missing creds is rejected even in a configured state."""
    with pytest.raises(CallError):
        await _run_heartbeat(Status.CONFIGURED.name, None)


@pytest.mark.asyncio
async def test_create_cert_401_deregisters_and_fails():
    service = TNCACMEService(MagicMock())
    targets = []

    async def mock_call2(target, *args, **kwargs):
        targets.append(target)
        if target is service.s.tn_connect.hostname.register_update_ips:
            return {'response': {'nas.acc.truenas.direct': '1.2.3.4'}}
        return None

    service.middleware.call2 = AsyncMock(side_effect=mock_call2)
    error = UnauthorizedError('TrueNAS Connect rejected the system token while fetching the ACME config')
    with patch(
        'middlewared.plugins.truenas_connect.acme.config_internal',
        new_callable=AsyncMock, return_value={'jwt_token': 'test_token'},
    ), patch('middlewared.plugins.truenas_connect.acme.create_cert', new_callable=AsyncMock, side_effect=error):
        with pytest.raises(CallError, match='rejected the system token'):
            await service.create_cert(MagicMock())

    assert service.s.tn_connect.handle_deregistration in targets


@pytest.mark.asyncio
async def test_renew_cert_failure_after_deregistration_leaves_status_alone():
    service = TNCACMEService(MagicMock())

    async def mock_call2(target, *args, **kwargs):
        if target is service.s.tn_connect.acme.check_renewal_needed:
            return True, 'cid'
        if target is service.s.tn_connect.config:
            return MagicMock(certificate=15, enabled=False)
        if target is service.s.tn_connect.acme.create_cert:
            raise CallError('TrueNAS Connect rejected the system token')
        raise AssertionError(f'unexpected call2 target: {target}')

    service.middleware.call2 = AsyncMock(side_effect=mock_call2)
    with patch('middlewared.plugins.truenas_connect.acme.set_status', new_callable=AsyncMock) as set_status:
        await service.renew_cert()

    assert [c.args[1] for c in set_status.await_args_list] == ['CERT_RENEWAL_IN_PROGRESS']


def test_cert_renewal_failure_is_configured_state():
    assert Status.CERT_RENEWAL_FAILURE.name in CONFIGURED_TNC_STATES


@pytest.mark.asyncio
async def test_sync_ips_proceeds_in_renewal_failure():
    """sync_ips must not early-return when the box is in CERT_RENEWAL_FAILURE."""
    service = TNCHostnameService(MagicMock())
    service.config = AsyncMock(return_value={})
    service.register_update_ips = AsyncMock(return_value={'error': None})

    async def mock_call2(f, *args, **kwargs):
        if f is service.middleware.services.tn_connect.config:
            return make_tnc_entry(status=Status.CERT_RENEWAL_FAILURE.name)
        elif f is service.middleware.services.system.general.config:
            return MagicMock(ui_address=['0.0.0.0'], ui_v6address=['::'])
        raise ValueError(f'Unexpected: {f}')

    service.middleware.call2 = AsyncMock(side_effect=mock_call2)
    service.middleware.call_hook = AsyncMock()

    async def mock_middleware_call(method, *args, **kwargs):
        if method == 'failover.is_single_master_node':
            return True
        elif method == 'cache.get':
            raise KeyError('miss')
        elif method == 'cache.put':
            return None
        raise ValueError(f'Unexpected: {method}')

    service.middleware.call = AsyncMock(side_effect=mock_middleware_call)

    with patch(
        'middlewared.plugins.truenas_connect.hostname.get_effective_ips',
        new_callable=AsyncMock, return_value=['192.168.1.10'],
    ):
        await service.sync_ips(event_details={'type': 'ipaddress.change', 'iface': 'ens3'})

    service.register_update_ips.assert_called_once()


@pytest.mark.asyncio
async def test_handle_deregistration_unsets_and_deletes_cert():
    """A configured box with a cert is unset, an alert raised, and the cert deleted."""
    from middlewared.plugins.truenas_connect import internal

    ctx = MagicMock()
    ctx.middleware = MagicMock()
    ctx.middleware.call = AsyncMock()
    ctx.middleware.send_event = MagicMock()
    ctx.middleware.call_hook = AsyncMock()
    ctx.call2 = AsyncMock(return_value=MagicMock(model_dump=MagicMock(return_value={})))

    with patch.object(
        internal, 'config_internal',
        new=AsyncMock(return_value={'status': Status.CONFIGURED.name, 'certificate': 15, 'id': 1}),
    ), patch.object(internal, 'unset_registration_details', new=AsyncMock()) as unset, \
            patch.object(internal, 'delete_cert', new=AsyncMock()) as delete_cert:
        await internal.handle_tnc_deregistration(ctx)

    unset.assert_awaited_once_with(ctx, False)
    delete_cert.assert_awaited_once_with(ctx, 15)
    ctx.middleware.send_event.assert_called_once()
    ctx.middleware.call_hook.assert_awaited_once_with('tn_connect.certificate.changed')
    # datastore.update flips enabled off and applies the unset payload
    update_call = next(
        c for c in ctx.middleware.call.call_args_list if c.args[0] == 'datastore.update'
    )
    payload = update_call.args[3]
    assert payload['enabled'] is False
    assert payload['certificate'] is None
    assert payload['status'] == Status.DISABLED.name


@pytest.mark.asyncio
async def test_handle_deregistration_noop_when_already_unset():
    """Idempotent: already DISABLED with no cert performs no datastore write or cert delete."""
    from middlewared.plugins.truenas_connect import internal

    ctx = MagicMock()
    ctx.middleware = MagicMock()
    ctx.middleware.call = AsyncMock()
    ctx.call2 = AsyncMock()

    with patch.object(
        internal, 'config_internal',
        new=AsyncMock(return_value={'status': Status.DISABLED.name, 'certificate': None, 'id': 1}),
    ), patch.object(internal, 'unset_registration_details', new=AsyncMock()) as unset, \
            patch.object(internal, 'delete_cert', new=AsyncMock()) as delete_cert:
        await internal.handle_tnc_deregistration(ctx)

    unset.assert_not_called()
    delete_cert.assert_not_called()
    ctx.middleware.call.assert_not_called()


@pytest.fixture
def update_part():
    """A config service part that records its writes and calls in `part.log`."""
    log = []
    ctx = MagicMock()
    ctx.middleware.create_task = asyncio.create_task

    async def call(method, *args, **kwargs):
        if method == 'datastore.update':
            log.append(('update', args[2]))

    async def call2(f, *args, **kwargs):
        if f is ctx.middleware.services.auth.close_connectd_connections:
            log.append(('close', args[0]))
        elif f is ctx.middleware.services.tn_connect.revoke_all_keys:
            log.append(('revoke_all_keys',))

    ctx.middleware.call = AsyncMock(side_effect=call)
    ctx.middleware.call2 = AsyncMock(side_effect=call2)
    ctx.middleware.call_hook = AsyncMock()
    part = TrueNASConnectConfigServicePart(ctx)
    part.log = log
    part.config = AsyncMock(return_value=make_tnc_entry(remote_access_enabled=True))
    return part


@pytest.mark.asyncio
async def test_disable_ends_remote_access_even_if_truenas_connect_fails(update_part):
    with patch(
        'middlewared.plugins.truenas_connect.config.unset_registration_details',
        new=AsyncMock(side_effect=CallError('Failed to revoke account')),
    ), pytest.raises(CallError, match='Failed to revoke account'):
        await update_part.do_update(TrueNASConnectUpdate(enabled=False, remote_access_enabled=False))

    assert update_part.log == [('update', {'remote_access_enabled': False}), ('close', None), ('revoke_all_keys',)]


@pytest.mark.asyncio
async def test_disable_finishes_when_the_callers_connection_is_closed(update_part):
    """The caller may use remote access itself: closing its connection cancels the call."""
    started, proceed, done = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def unset(*args):
        started.set()
        await proceed.wait()

    update_part.middleware.call_hook = AsyncMock(side_effect=lambda *args: done.set())
    with patch('middlewared.plugins.truenas_connect.config.unset_registration_details', new=unset), \
            patch('middlewared.plugins.truenas_connect.config.remove_tnc_license', new=AsyncMock()):
        caller = asyncio.create_task(update_part.do_update(TrueNASConnectUpdate(enabled=False)))
        await started.wait()
        caller.cancel()
        with pytest.raises(asyncio.CancelledError):
            await caller
        proceed.set()
        await asyncio.wait_for(done.wait(), 5)

    assert any(entry[0] == 'update' and entry[1].get('enabled') is False for entry in update_part.log)


@pytest.mark.asyncio
async def test_turning_remote_access_off_closes_its_connections(update_part):
    await update_part.do_update(TrueNASConnectUpdate(remote_access_enabled=False))

    assert update_part.log == [('update', {'remote_access_enabled': False}), ('close', None)]


@pytest.mark.asyncio
@pytest.mark.parametrize('key_ids,closed', [
    (['key-1'], {'first', 'second'}),
    (None, {'first', 'second', 'other'}),
    ([], set()),
])
async def test_close_connectd_connections(key_ids, closed):
    def app(session_id, key_id):
        origin = MagicMock(tn_connectd=MagicMock(key_id=key_id) if key_id else None)
        # No matter whether it is logged in
        return MagicMock(session_id=session_id, origin=origin, ws=MagicMock(close=AsyncMock()))

    apps = [app('first', 'key-1'), app('second', 'key-1'), app('other', 'key-2'), app('local', None)]
    # A connection that can't be closed doesn't keep the others open
    apps[0].ws.close.side_effect = ConnectionResetError()
    tasks = []
    middleware = MagicMock()
    middleware.get_wsclients.return_value = apps
    middleware.create_task = lambda coro: tasks.append(asyncio.create_task(coro))
    token_manager = MagicMock()

    close_connectd_connections_impl(middleware, token_manager, key_ids)
    await asyncio.gather(*tasks)

    assert {a.session_id for a in apps if a.ws.close.await_count} == closed
    assert {c.args[0] for c in token_manager.destroy_by_session_id.call_args_list} == closed


@pytest.mark.asyncio
@pytest.mark.parametrize('locked', [True, False])
async def test_locking_a_user_closes_their_connections(mock_context, locked):
    async def call(method, name, *args):
        if name == enrolled_keys.KEYS_DATASTORE:
            return [{'key_id': 'key-1'}]
        return [{'uid': 3000}] if locked else []

    mock_context.middleware.call = AsyncMock(side_effect=call)
    with patch.object(enrolled_keys, 'send_keys_changed', new=AsyncMock()) as send:
        await enrolled_keys.user_updated_impl(mock_context, 3000)

    send.assert_awaited_once()
    if locked:
        mock_context.call2.assert_awaited_once_with(mock_context.s.auth.close_connectd_connections, ['key-1'])
    else:
        mock_context.call2.assert_not_awaited()


def _cert_date(days_from_now):
    return (utc_now() + timedelta(days=days_from_now)).strftime('%a %b %d %H:%M:%S %Y')


def _make_acme_service(acme_cfg, issued_days_ago=30, expires_in_days=60):
    """Build a TNCACMEService whose call_sync2 dispatches by service-shortcut identity.

    Returns (service, dereg_calls); dereg_calls records when handle_deregistration is invoked.
    """

    service = TNCACMEService(MagicMock())
    service.middleware.call_sync2 = MagicMock(return_value=MagicMock(
        certificate='PEM', from_=_cert_date(-issued_days_ago), until=_cert_date(expires_in_days),
        expired=False, renew_days=10,
    ))
    dereg_calls = []

    def dispatch(target, *args, **kwargs):
        if target is service.s.tn_connect.config:
            return MagicMock(certificate=15)
        if target is service.s.tn_connect.acme.config:
            return acme_cfg
        if target is service.s.tn_connect.handle_deregistration:
            dereg_calls.append(True)
            return None
        raise AssertionError(f'unexpected call_sync2 target: {target}')

    service.call_sync2 = MagicMock(side_effect=dispatch)
    return service, dereg_calls


def test_check_renewal_non_401_error_does_not_deregister():
    service, dereg_calls = _make_acme_service(
        {'status_code': 500, 'error': 'HTTP 500: boom', 'acme_details': {}},
    )
    with patch('middlewared.plugins.truenas_connect.acme.get_cert_id', return_value='cid'):
        result = service.check_renewal_needed()
    assert result == (False, None)
    assert dereg_calls == []


def test_check_renewal_error_without_status_code_does_not_deregister():
    """acme_config's early-return omits status_code; .get() must not raise or trigger dereg."""
    service, dereg_calls = _make_acme_service(
        {'error': 'TrueNAS Connect is not enabled or not configured properly', 'acme_details': {}},
    )
    with patch('middlewared.plugins.truenas_connect.acme.get_cert_id', return_value='cid'):
        result = service.check_renewal_needed()
    assert result == (False, None)
    assert dereg_calls == []


@pytest.mark.parametrize('renewal_info, issued_days_ago, expires_in_days, expected', [
    ({'error': 'ARI request failed: HTTP 404', 'status_code': 404}, 30, 60, (True, None)),
    ({'error': 'ARI request failed: HTTP 400', 'status_code': 400}, 30, 60, (True, None)),
    ({'error': 'ARI request failed: HTTP 404', 'status_code': 404}, 1, 60, (False, None)),
    ({'error': 'ARI request failed: HTTP 429', 'status_code': 429}, 30, 60, (False, None)),
    ({'error': 'ARI server error after 4 attempts: HTTP 503'}, 80, 5, (True, None)),
    (
        {'error': None, 'suggested_window': {'start': utc_now(naive=False) + timedelta(days=30),
                                             'end': utc_now(naive=False) + timedelta(days=32)}},
        80, 5, (True, 'cid'),
    ),
])
def test_check_renewal_ari_outcome(renewal_info, issued_days_ago, expires_in_days, expected):
    service, _ = _make_acme_service(
        {'error': None, 'acme_details': {'renewal_info': 'https://ari.example/'}},
        issued_days_ago=issued_days_ago, expires_in_days=expires_in_days,
    )
    with (
        patch('middlewared.plugins.truenas_connect.acme.get_cert_id', return_value='cid'),
        patch('middlewared.plugins.truenas_connect.acme.fetch_renewal_info', return_value=renewal_info),
    ):
        assert service.check_renewal_needed() == expected


@pytest.mark.asyncio
async def test_state_check_failure_triggers_renew_and_heartbeat():
    from middlewared.plugins.truenas_connect import state as state_mod

    ctx = MagicMock()
    ctx.middleware = MagicMock()
    ctx.middleware.create_task = MagicMock()
    ctx.call2 = AsyncMock(return_value=make_tnc_entry(status=Status.CERT_RENEWAL_FAILURE.name))

    await state_mod.state_check_impl(ctx, restart_ui=False)

    # One task for renew_cert (recovery branch) + heartbeat_start and refresh_details
    # (CONFIGURED_TNC_STATES) + truenas-connectd's sync, which state_check always schedules.
    assert ctx.middleware.create_task.call_count == 4


# --- Heartbeat request payload --------------------------------------------------------------------

def _license_info(id_='LIC-1'):
    """The same object `truenas.license.info_private` hands production."""
    return LicenseInfo(
        id=id_,
        type=LicenseType.ENTERPRISE,
        model='H10',
        support_expires_at=date(2026, 4, 30),
        features={
            'SUPPORT': FeatureInfo(
                name='SUPPORT',
                start_date=date(2026, 4, 8),
                expires_at=date(2026, 4, 30),
                type='GOLD',
            ),
        },
        serials=('TEST-000001',),
        enclosures={'E24': 3},
        contract_type='GOLD',
        origin=LicenseOrigin.ISSUED,
        issued_at='2026-04-08T12:34:56Z',
    )


def _payload_ctx(license_info, fingerprint='FP', fingerprint_raises=False):
    """ctx whose call2 serves the methods _build_payload needs."""
    ctx = MagicMock()
    ctx.middleware = MagicMock()

    async def mock_call2(method, *args, **kwargs):
        if method is ctx.s.truenas.license.info_private:
            return license_info
        if method is ctx.s.metrics.system_stats:
            return {}
        if method is ctx.s.truenas.license.fingerprint:
            if fingerprint_raises:
                raise CallError('daemon down')
            return fingerprint
        return []  # app.query / vm.query / alert.list all return lists

    ctx.call2 = AsyncMock(side_effect=mock_call2)
    return ctx


@pytest.mark.asyncio
async def test_build_payload_reports_fingerprint_and_license_id():
    from middlewared.plugins.truenas_connect import heartbeat as hb
    ctx = _payload_ctx(license_info=_license_info(), fingerprint='FP-XYZ')
    payload = await hb._build_payload(ctx)
    assert payload['fingerprint'] == 'FP-XYZ'
    assert payload['license_id'] == 'LIC-1'
    assert payload['issued_at'] == '2026-04-08T12:34:56Z'


@pytest.mark.asyncio
async def test_build_payload_license_id_null_when_unlicensed():
    from middlewared.plugins.truenas_connect import heartbeat as hb
    ctx = _payload_ctx(license_info=None)
    payload = await hb._build_payload(ctx)
    assert payload['license_id'] is None
    assert payload['issued_at'] is None


@pytest.mark.asyncio
async def test_build_payload_fingerprint_failure_degrades_to_null():
    from middlewared.plugins.truenas_connect import heartbeat as hb
    ctx = _payload_ctx(license_info=_license_info(), fingerprint_raises=True)
    payload = await hb._build_payload(ctx)
    assert payload['fingerprint'] is None
    assert payload['license_id'] == 'LIC-1'  # other fields still populated


# --- License install (dedup + always-install + never crash) ---------------------------------------

def _install_ctx(installed_raw, upload_raises=False):
    ctx = MagicMock()
    ctx.middleware = MagicMock()

    async def mock_call(method, *args, **kwargs):
        if method == 'system.license':
            return {'raw_license': installed_raw} if installed_raw is not None else None
        raise ValueError(f'Unexpected: {method}')

    ctx.middleware.call = AsyncMock(side_effect=mock_call)

    async def mock_call2(method, *args, **kwargs):
        if method is ctx.s.truenas.license.upload:
            if upload_raises:
                raise CallError('bad license')
            return None
        raise ValueError(f'Unexpected: {method}')

    ctx.call2 = AsyncMock(side_effect=mock_call2)
    return ctx


def _upload_calls(ctx):
    return [c for c in ctx.call2.call_args_list if c.args[0] is ctx.s.truenas.license.upload]


@pytest.mark.asyncio
async def test_maybe_install_license_installs_when_different():
    from middlewared.plugins.truenas_connect import heartbeat as hb
    ctx = _install_ctx(installed_raw='OLD-PEM')
    await hb._maybe_install_license(ctx, 'NEW-PEM')
    calls = _upload_calls(ctx)
    assert len(calls) == 1
    assert calls[0].args[1] == 'NEW-PEM'


@pytest.mark.asyncio
async def test_maybe_install_license_installs_when_no_current():
    from middlewared.plugins.truenas_connect import heartbeat as hb
    ctx = _install_ctx(installed_raw=None)
    await hb._maybe_install_license(ctx, 'NEW-PEM')
    assert len(_upload_calls(ctx)) == 1


@pytest.mark.asyncio
async def test_maybe_install_license_skips_when_identical():
    from middlewared.plugins.truenas_connect import heartbeat as hb
    # Trailing whitespace differs but content matches -> dedup must skip.
    ctx = _install_ctx(installed_raw='SAME-PEM')
    await hb._maybe_install_license(ctx, '  SAME-PEM\n')
    assert _upload_calls(ctx) == []


@pytest.mark.asyncio
async def test_maybe_install_license_swallows_upload_error():
    from middlewared.plugins.truenas_connect import heartbeat as hb
    ctx = _install_ctx(installed_raw='OLD-PEM', upload_raises=True)
    # Must not raise -- a failed install cannot kill the heartbeat loop.
    await hb._maybe_install_license(ctx, 'NEW-PEM')
    assert len(_upload_calls(ctx)) == 1


# --- Token rotation persistence -------------------------------------------------------------------

@pytest.mark.asyncio
async def test_persist_new_token_writes_and_updates_in_memory():
    from middlewared.plugins.truenas_connect import heartbeat as hb

    ctx = MagicMock()
    ctx.middleware = MagicMock()
    ctx.middleware.call = AsyncMock()
    tnc_config = {'id': 1, 'jwt_token': 'OLD'}
    decoded = {'account_id': 'a', 'system_id': 's'}
    ctx.call2 = AsyncMock(return_value=make_tnc_entry())

    with patch.object(hb, 'decode_and_validate_token', return_value=decoded):
        await hb._persist_new_token(ctx, tnc_config, 'NEW-TOKEN')

    update_call = next(c for c in ctx.middleware.call.call_args_list if c.args[0] == 'datastore.update')
    assert update_call.args[1] == 'truenas_connect'
    assert update_call.args[3] == {'jwt_token': 'NEW-TOKEN', 'registration_details': decoded}
    # In-memory config updated so the next request authenticates with the new token.
    assert tnc_config['jwt_token'] == 'NEW-TOKEN'
    assert tnc_config['registration_details'] == decoded


@pytest.mark.asyncio
async def test_persist_new_token_skips_invalid_token():
    from middlewared.plugins.truenas_connect import heartbeat as hb

    ctx = MagicMock()
    ctx.middleware = MagicMock()
    ctx.middleware.call = AsyncMock()
    tnc_config = {'id': 1, 'jwt_token': 'OLD'}

    with patch.object(hb, 'decode_and_validate_token', side_effect=ValueError('bad')):
        await hb._persist_new_token(ctx, tnc_config, 'BROKEN')

    ctx.middleware.call.assert_not_called()
    assert tnc_config['jwt_token'] == 'OLD'  # unchanged


# --- 2xx response dispatch ------------------------------------------------------------------------

@pytest.mark.asyncio
@pytest.mark.parametrize('body, expect_token, expect_license', [
    # A token is persisted whenever new_token is present -- even with token_status='active', which is
    # the decoupling the reviewer asked for (rotation can be issued while the old token is active).
    ({'token_status': 'active', 'new_token': 'T'}, 'T', None),
    # A token under 'rotating' is likewise persisted.
    ({'token_status': 'rotating', 'new_token': 'T'}, 'T', None),
    # A PEM is installed whenever present, regardless of license_status.
    ({'license_status': 'pending', 'license': 'PEM'}, None, 'PEM'),
    ({'license_status': 'accepted', 'license': 'PEM'}, None, 'PEM'),
    # Both artifacts present -> both handled.
    ({'new_token': 'T', 'license': 'PEM'}, 'T', 'PEM'),
    # Empty fields / empty body -> nothing.
    ({'token_status': 'active', 'new_token': '', 'license_status': 'pending', 'license': ''}, None, None),
    ({}, None, None),
])
async def test_handle_heartbeat_response_dispatch(body, expect_token, expect_license):
    from middlewared.plugins.truenas_connect import heartbeat as hb

    ctx = MagicMock()
    tnc_config = {'id': 1}

    with patch.object(hb, '_persist_new_token', new=AsyncMock()) as persist, \
            patch.object(hb, '_maybe_install_license', new=AsyncMock()) as install:
        # 202 keeps the focus on field-driven routing without tripping the 205 fault check.
        await hb._handle_heartbeat_response(ctx, tnc_config, 202, body)

    if expect_token is None:
        persist.assert_not_called()
    else:
        persist.assert_awaited_once_with(ctx, tnc_config, expect_token)

    if expect_license is None:
        install.assert_not_called()
    else:
        install.assert_awaited_once_with(ctx, expect_license)


@pytest.mark.asyncio
async def test_handle_heartbeat_response_handles_token_and_license_together():
    """A single 205 may carry both a rotated token and a delivered license."""
    from middlewared.plugins.truenas_connect import heartbeat as hb

    ctx = MagicMock()
    tnc_config = {'id': 1}
    body = {'token_status': 'rotating', 'new_token': 'T', 'license_status': 'pending', 'license': 'PEM'}

    with patch.object(hb, '_persist_new_token', new=AsyncMock()) as persist, \
            patch.object(hb, '_maybe_install_license', new=AsyncMock()) as install:
        await hb._handle_heartbeat_response(ctx, tnc_config, 205, body)

    persist.assert_awaited_once_with(ctx, tnc_config, 'T')
    install.assert_awaited_once_with(ctx, 'PEM')


@pytest.mark.asyncio
async def test_handle_heartbeat_response_205_without_artifact_warns():
    """A 205 promising an artifact but carrying none is a TNC fault we must surface, not skip."""
    from middlewared.plugins.truenas_connect import heartbeat as hb

    ctx = MagicMock()
    body = {'token_status': 'active', 'license_status': 'pending', 'license': '', 'new_token': ''}

    with patch.object(hb, '_persist_new_token', new=AsyncMock()) as persist, \
            patch.object(hb, '_maybe_install_license', new=AsyncMock()) as install, \
            patch.object(hb.logger, 'warning') as warn:
        await hb._handle_heartbeat_response(ctx, {'id': 1}, 205, body)

    persist.assert_not_called()
    install.assert_not_called()
    assert any('no license or token' in str(c.args[0]) for c in warn.call_args_list)


@pytest.mark.asyncio
async def test_handle_heartbeat_response_202_pending_without_pem_is_quiet():
    """A 202 with pending-but-no-PEM is normal (signing in progress) and must not warn."""
    from middlewared.plugins.truenas_connect import heartbeat as hb

    ctx = MagicMock()
    body = {'token_status': 'active', 'license_status': 'pending', 'license': '', 'new_token': ''}

    with patch.object(hb, '_maybe_install_license', new=AsyncMock()) as install, \
            patch.object(hb.logger, 'warning') as warn:
        await hb._handle_heartbeat_response(ctx, {'id': 1}, 202, body)

    install.assert_not_called()
    warn.assert_not_called()


@pytest.mark.parametrize('api_version', sorted(
    p.parent.name for p in pathlib.Path(middlewared.api.__file__).parent.glob('v*/tn_connect.py')
))
def test_registration_uri_result_allows_uris_over_the_default_string_limit(api_version):
    # The URI carries the PEM license, which takes it past the default string limit.
    uri = 'https://tnc.example/?license=' + 'A' * MAX_LENGTH
    model = importlib.import_module(f'middlewared.api.{api_version}.tn_connect').TrueNASConnectGetRegistrationUriResult
    assert serialize_result(model, uri, expose_secrets=False, allow_fallback=False) == uri


POST_INSTALL_TNC_CONFIG = {
    'enabled': True,
    'initialization_completed': True,
    'certificate_public_key': 'certificate',
    'certificate_private_key': 'private key',
    'csr_public_key': 'csr',
    'heartbeat_service_base_url': 'https://heartbeat.example.com',
    'jwt_token': 'token',
    'registration_details': {},
    'account_service_base_url': 'https://account.example.com',
    'leca_service_base_url': 'https://leca.example.com',
    'tnc_base_url': 'https://tnc.example.com',
}


@pytest.mark.parametrize('missing_key', ['csr_public_key', 'heartbeat_service_base_url', 'tnc_base_url'])
@pytest.mark.asyncio
async def test_post_install_with_a_missing_key_writes_nothing(missing_key):
    context = MagicMock()
    context.middleware.call = AsyncMock()
    tnc_config = dict(POST_INSTALL_TNC_CONFIG)
    del tnc_config[missing_key]

    with pytest.raises(KeyError):
        await post_install_process_impl(context, {'tnc_config': tnc_config})

    # Before, the certificate was inserted before some of the keys were read
    context.middleware.call.assert_not_called()
