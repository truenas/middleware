import errno
import ipaddress
from os import curdir as dot
import socket

from middlewared.api.base import validate
from middlewared.api.current import NetworkConfigurationUpdate, QueryOptions, ServiceOptions
from middlewared.auth import TruenasNodeSessionManagerCredentials
from middlewared.job import Job
from middlewared.plugins.dns_client import DNSClientForwardLookupData, DNSClientOptions
from middlewared.plugins.network_.common import DEFAULT_NETWORK_DOMAIN
from middlewared.service import Service, job, pass_app
from middlewared.service_exception import CallError
from middlewared.utils.directoryservices.common import ds_config_to_fqdn
from middlewared.utils.directoryservices.constants import DEF_SVC_OPTS, DomainJoinResponse, DSStatus, DSType
from middlewared.utils.directoryservices.dns import (
    NSUPDATE_LOCK,
    dns_record_is_expired,
    remove_dns_record_state,
    update_dns_record_state,
)
from middlewared.utils.directoryservices.krb5 import kdc_saf_cache_get, kdc_saf_cache_set, kerberos_ticket

from .activedirectory_join_mixin import ADJoinMixin
from .ipa_join_mixin import IPAJoinMixin
from .ldap_join_mixin import LDAPJoinMixin


class DomainConnection(
    Service,
    ADJoinMixin,
    IPAJoinMixin,
    LDAPJoinMixin,
):

    class Config:
        namespace = 'directoryservices.connection'
        cli_private = True
        private = True

    def _get_enabled_ds(self):
        server_type = self.middleware.call_sync('directoryservices.config')['service_type']
        if server_type is None:
            return None

        return DSType(server_type)

    @pass_app()
    def deactivate_standby(self, app, service_type) -> None:
        if app and not isinstance(app.authenticated_credentials, TruenasNodeSessionManagerCredentials):
            raise CallError(f'{type(app.authenticated_credentials)}: unexpected credential type for endpoint.')

        if self.middleware.call_sync('failover.is_single_master_node'):
            self.logger.warning('deactivate_standby() called on controller that is not standby.')
            return

        ds_type = DSType(service_type)
        self.middleware.call_sync('directoryservices.health.set_state', ds_type.value, DSStatus.DISABLED.name)
        self.middleware.call_sync('kerberos.stop')
        for etc_file in ds_type.etc_files:
            self.middleware.call_sync('etc.generate', etc_file)

        self.restart_services(ds_type.value, False)

    def restart_services(self, service_type: str, enabled: bool) -> None:
        """ Restart the daemons of a directory service. sssd is stopped instead when `enabled` is False. Raises
        CallError if a restarted daemon is not running. """
        for svc in DSType(service_type).services:
            if svc == 'sssd' and not enabled:
                self.call_sync2(
                    self.s.service.control, 'STOP', svc, validate(ServiceOptions, DEF_SVC_OPTS)
                ).wait_sync(raise_error=True)
            elif not self.call_sync2(
                self.s.service.control, 'RESTART', svc, validate(ServiceOptions, DEF_SVC_OPTS)
            ).wait_sync(raise_error=True):
                raise CallError(f'{svc}: service is not running after restart.')

    def sync_standby(self, service_type: str, enabled: bool) -> None:
        """ Activate or deactivate the directory service on the standby controller. It logs failures instead of
        raising them. """
        if self.middleware.call_sync('failover.status') != 'MASTER':
            return

        try:
            if enabled:
                self.middleware.call_sync(
                    'failover.call_remote', 'directoryservices.connection.activate_standby', [kdc_saf_cache_get()]
                )
            else:
                self.middleware.call_sync(
                    'failover.call_remote', 'directoryservices.connection.deactivate_standby', [service_type]
                )
        except Exception:
            self.logger.warning('%s: failed to update the standby controller', service_type, exc_info=True)

    @pass_app()
    def activate_standby(self, app, kdc_affinity) -> None:
        """ Activate the standby controller. This should be called through failover.call_remote. This
        should be used after successfully setting up directory services on the active controller.

        ``kdc_affinity`` may be either the new dict form ``{"host": ..., "ip": ...}`` or the
        legacy single-string IP form (still produced by older active controllers during a mixed
        upgrade). """
        if app and not isinstance(app.authenticated_credentials, TruenasNodeSessionManagerCredentials):
            raise CallError(f'{type(app.authenticated_credentials)}: unexpected credential type for endpoint.')

        if self.middleware.call_sync('failover.is_single_master_node'):
            self.logger.warning('activate_standby() called on controller that is not standby.')
            return

        if kdc_affinity:
            try:
                ipaddress.ip_address(kdc_affinity)
            except (TypeError, ValueError):
                # New dict form: {"host": ..., "ip": ...}
                host = kdc_affinity.get('host') or None
                ip = kdc_affinity.get('ip') or None
                if host or ip:
                    kdc_saf_cache_set(host=host, ip=ip)
            else:
                # Legacy active controller sent a bare IP string.
                kdc_saf_cache_set(ip=kdc_affinity)

        # This is largely the same as normal `activate()` with addition of clearing local caches
        # and replacing state file (secrets.tdb).
        match (enabled_ds := self._get_enabled_ds()):
            case None:
                return
            case DSType.IPA:
                self.middleware.call_sync('directoryservices.secrets.restore')
                self._reconcile_standby_local_sid()
                activate_fn = self._ipa_activate
            case DSType.AD:
                self.middleware.call_sync('directoryservices.secrets.restore')
                self._reconcile_standby_local_sid()
                activate_fn = self._ad_activate
            case DSType.LDAP:
                activate_fn = self._ldap_activate
            case _:
                raise ValueError(f'{enabled_ds}: unknown directory service')

        try:
            activate_fn()
        except Exception:
            # We'll squash the exception here since we may still have some hope of recovery in
            # next call
            self.logger.warning('%s: failed to activate directory service', enabled_ds, exc_info=True)

        try:
            self.middleware.call_sync('directoryservices.health.recover')
        except Exception:
            self.logger.warning('Failed to become healthy on standby controller', exc_info=True)

    def _reconcile_standby_local_sid(self) -> None:
        """
        Ensure the standby's restored secrets.tdb carries the authoritative local server
        SID before winbindd starts.

        ``directoryservices.secrets.restore`` replays the ``SECRETS/SID/{netbios}`` value
        that was current when the backup was taken, which can lag the database value. If
        left unreconciled, winbindd starts with a stale local SAM domain SID. That state
        cannot self-heal via a winbindd restart on the standby (the wrong SID is persisted
        in secrets.tdb, so a restart just re-reads it), so it is rewritten here, before
        winbindd starts, to keep the standby correct ahead of any failover.

        This is best effort: a failure to reconcile is logged and swallowed rather than
        aborting standby activation. The activation and health-recovery steps that follow
        this call are wrapped for the same reason, and the periodic health check provides a
        further backstop once this controller is promoted.
        """
        try:
            if not self.middleware.call_sync('datastore.config', 'services.cifs')['cifs_SID']:
                # Without a stored SID, smb.local_server_sid() would synthesize a fresh random
                # SID on every call on the standby (it only persists on the active controller),
                # so reconciling here would stamp a bogus SID. A directory-services-enabled
                # server always has this set, so treat its absence as a skip, not an error.
                self.logger.warning(
                    'Local server SID is not set in configuration; skipping standby SID reconciliation.'
                )
                return

            self.middleware.call_sync('smb.set_system_sid')
        except Exception:
            self.logger.warning(
                'Failed to reconcile local server SID on standby controller', exc_info=True
            )

    def activate(self) -> int:
        """ Generate etc files and start services, then start cache fill job and return job id """
        match (enabled_ds := self._get_enabled_ds()):
            case None:
                return
            case DSType.IPA:
                self._ipa_activate()
            case DSType.AD:
                self._ad_activate()
            case DSType.LDAP:
                self._ldap_activate()
            case _:
                raise ValueError(f'{enabled_ds}: unknown directory service')

        return self.middleware.call_sync('directoryservices.cache.refresh_impl').id

    def _create_nsupdate_payload(self, fqdn: str, cmd_type: str, do_ptr: bool = False):
        if fqdn.startswith('localhost'):
            raise CallError(f'{fqdn}: Invalid domain name.')

        if not fqdn.endswith(dot):
            fqdn += dot

        payload = []
        if self.middleware.call_sync('failover.licensed'):
            master, backup, init = self.middleware.call_sync('failover.vip.get_states')
            for master_iface in self.call_sync2(self.s.interface.query, [["id", "in", master + backup]]):
                for alias in master_iface.failover_virtual_aliases:
                    addr = ipaddress.ip_address(alias.address)
                    payload.append({
                        'command': cmd_type,
                        'name': fqdn,
                        'address': str(addr),
                        'do_ptr': do_ptr,
                        'type': 'A' if addr.version == 4 else 'AAAA'
                    })
        else:
            for ip in self.call_sync2(self.s.interface.ip_in_use):
                addr = ipaddress.ip_address(ip.address)
                payload.append({
                    'command': cmd_type,
                    'name': fqdn,
                    'address': str(addr),
                    'do_ptr': do_ptr,
                    'type': 'A' if addr.version == 4 else 'AAAA'
                })

        return payload

    def dns_lookup_kdcs(self) -> list[str]:
        """ This method uses DNS to find KDCs for the currently configured kerberos realm. If
        TrueNAS is joined to active directory then we will try to find site-specific ones so that
        we don't walk off to a domain controller on the other side of the world. At most three
        KDCs are returned. Results are cached for up to 24 hours.

        Args:
            None
        Returns:
            list of IP addresses for KDCs in our site

        Raises:
            None (in case of error returns an empty list)
        """
        config = self.middleware.call_sync('directoryservices.config')
        kdcs_out = []
        if not config['enable']:
            return kdcs_out

        # Construct our query
        realm = config['kerberos_realm']
        site = None

        ds_type = DSType(config['service_type'])

        match ds_type:
            case DSType.IPA:
                # We may be in early setup process and so if realm isn't available in configuration
                # we'll use the provided IPA domain name
                if not realm:
                    realm = config['configuration']['domain']
            case DSType.AD:
                if not realm:
                    realm = config['configuration']['domain']

                site = config['configuration']['site']
            case _:
                pass

        if not realm:
            # Somehow we don't have a proper configuration. Perhaps this is openldap bind
            # without realm configuration.
            return kdcs_out

        if site:
            query_name = f'_kerberos._tcp.{site}._sites.{realm}.'
        else:
            query_name = f'_kerberos._tcp.{realm}.'

        try:
            return self.middleware.call_sync('cache.get', query_name, 'VOLATILE')
        except KeyError:
            pass

        # SRV records get us names. We'll artificially limit ourselves to 20 of them here
        try:
            srv_results = self.call_sync2(self.s.dnsclient.forward_lookup, DNSClientForwardLookupData(
                names=[query_name],
                record_types=['SRV'],
                query_options=QueryOptions(order_by=['priority', 'weight'], limit=20),
                dns_client_options=DNSClientOptions(timeout=config['timeout']),
            ))
        except Exception:
            self.logger.error('%s: failed to look up KDCs for realm [%s]',
                              query_name, realm, exc_info=True)
            return kdcs_out

        # now resolve the names to addresses
        try:
            results = self.call_sync2(self.s.dnsclient.forward_lookup, DNSClientForwardLookupData(
                names=[entry.target for entry in srv_results],
                record_types=['A', 'AAAA'],
                dns_client_options=DNSClientOptions(timeout=config['timeout'], raise_error='NEVER'),
            ))
        except Exception:
            self.logger.error('%s: failed to look up KDCs for realm [%s]',
                              query_name, realm, exc_info=True)
            return kdcs_out

        # Complex environments will have potentially many KDCs and some of them
        # will inevitably be down. We need to walk the list and find a few that
        # are actually connectable.
        for entry in results:
            with socket.socket(
                family=socket.AF_INET if entry.type == 'A' else socket.AF_INET6,
                type=socket.SOCK_STREAM
            ) as s:
                s.settimeout(1)
                try:
                    s.connect((entry.address, 88))
                except Exception:
                    self.logger.debug('%s: connection to kdc failed. Omitting from list',
                                      entry.address, exc_info=True)
                    continue

                kdcs_out.append(entry.address)
                if len(kdcs_out) == 3:
                    break

        if kdcs_out:
            # Store our results for up to 24 hours
            self.middleware.call_sync('cache.put', query_name, kdcs_out, 86400, 'VOLATILE')

        return kdcs_out

    @kerberos_ticket
    def register_dns(self, fqdn: str, do_ptr: bool = False):
        """
        This method performs DNS update via GSS-TSIG using middlewared's current kerberos credential.

        Args:
            `fqdn` - should be the fully qualified domain name of the TrueNAS server.

            `do_ptr` - set associated PTR record when registering fqdn. Not all domains will
            have a reverse zone configured and so detection should be done prior to calling
            this method.

        Returns:
            None

        Raises:
            TypeError
            ValueError
            CallError
        """
        with NSUPDATE_LOCK:
            if not isinstance(fqdn, str):
                raise TypeError(f'{type(fqdn)}: must be a string')
            elif dot not in fqdn:
                raise ValueError(f'{fqdn}: missing domain component of name')

            ds_config = self.middleware.call_sync('directoryservices.config')
            if not ds_config['enable']:
                raise CallError('Directory services must be enabled in order to register DNS')

            if not ds_config['enable_dns_updates']:
                raise CallError('DNS updates are disabled for the directory service')

            ds_type_str = ds_config['service_type']
            match ds_type_str:
                case DSType.AD.value | DSType.IPA.value:
                    pass
                case _:
                    raise CallError(f'{ds_type_str}: directory service type does not support DNS registration')

            if fqdn.startswith('localhost'):
                raise CallError(f'{fqdn}: Invalid domain name.')

            if not fqdn.endswith(dot):
                fqdn += dot

            payload = self._create_nsupdate_payload(fqdn, 'ADD', do_ptr)
            self.middleware.call_sync('dns.nsupdate', {'ops': payload})
            update_dns_record_state(fqdn)

            # Update the domain setting in the network configuration
            domain = ds_config['configuration']['domain']
            self.middleware.call_sync2(
                self.middleware.services.network.configuration.update,
                NetworkConfigurationUpdate(domain=domain.lower()),
            )

    def renew_dns(self):
        """
        Perform automatic renewal of our expected DNS records through nsupdate / GSS-TSIG using the
        current kerberos credential.
        """
        with NSUPDATE_LOCK:
            ds_config = self.middleware.call_sync('directoryservices.config')
            if not ds_config['enable'] or not ds_config['enable_dns_updates']:
                # Server isn't configured for updates
                return

            if not ds_config['kerberos_realm']:
                # We use GSS-TSIG for updates. We can't do this if kerberos isn't configured
                raise RuntimeError('Unable to perform DNS update due to missing kerberos realm')

            if not self.middleware.call_sync('failover.is_single_master_node'):
                # We don't want standby controller trying to do nsupdate
                return

            sysdataset = self.middleware.call_sync('systemdataset.config')
            if not sysdataset['path']:
                # Our expected system dataset pool is not actually mounted. This is problematic
                # for DNS updates because we store some state about last time we attempted to
                # nsupdate there.
                raise FileNotFoundError(f'{sysdataset["basename"]}: system dataset not mounted')

            # This check has to happen after system dataset because the state file is stored
            # on the system dataset.
            fqdn = ds_config_to_fqdn(ds_config)
            if not dns_record_is_expired(fqdn):
                return

            # generate a renew payload. Currently we are only doing ptr updates on AD.
            # We are not deleting any old / incorrect entries. At least in AD case the outdated
            # entries will be scavenged within a week or so.
            payload = self._create_nsupdate_payload(fqdn, 'ADD', ds_config['service_type'] == DSType.AD.value)
            self.middleware.call_sync('dns.nsupdate', {'ops': payload})
            update_dns_record_state(fqdn)

    @kerberos_ticket
    def unregister_dns(self, fqdn: str, do_ptr: bool = False):
        with NSUPDATE_LOCK:
            if not isinstance(fqdn, str):
                raise TypeError(f'{type(fqdn)}: must be a string')
            elif dot not in fqdn:
                raise ValueError(f'{fqdn}: missing domain component of name')

            ds_config = self.middleware.call_sync('directoryservices.config')
            if not ds_config['enable']:
                raise CallError('Directory services must be enabled in order to deregister DNS')

            ds_type_str = ds_config['service_type']
            match ds_type_str:
                case DSType.AD.value | DSType.IPA.value:
                    pass
                case _:
                    raise CallError(f'{ds_type_str}: directory service type does not support DNS unregistration')

            if fqdn.startswith('localhost'):
                raise CallError(f'{fqdn}: Invalid domain name.')

            if not fqdn.endswith(dot):
                fqdn += dot

            payload = self._create_nsupdate_payload(fqdn, 'DELETE', do_ptr)
            self.middleware.call_sync('dns.nsupdate', {'ops': payload})
            remove_dns_record_state()

        # Remove domain setting in network.Configuration.
        # This can be done only after we've left a domain
        self.middleware.call_sync2(
            self.middleware.services.network.configuration.update,
            NetworkConfigurationUpdate(domain=DEFAULT_NETWORK_DOMAIN),
        )

    @kerberos_ticket
    def _test_is_joined(self, ds_type: DSType, domain: str) -> bool:
        """ Test to see whether TrueNAS is already joined to the domain

        Args:
            ds_type: Type of directory service that is being tested. Choices
                are DSType.AD and DSType.IPA
            domain: Name of domain to be joined. For AD domains this should
                be the pre-win2k domain, and for IPA domains the kerberos
                realm.

        Returns:
            True - joined to domain
            False - not joined to domain

        Raises:
            CallError
            TypeError
        """
        if not isinstance(ds_type, DSType):
            raise TypeError(f'{type(ds_type)}: DSType is required')

        match ds_type:
            case DSType.AD:
                is_joined_fn = self._ad_test_join
            case DSType.IPA:
                is_joined_fn = self._ipa_test_join
            case _:
                raise CallError(
                    f'{ds_type}: The configured directory service type does not support joining a domain.',
                    errno.EOPNOTSUPP
                )

        return is_joined_fn(domain)

    @job(lock="directoryservices_join_leave")
    @kerberos_ticket
    def join_domain(self, job: Job, force: bool = False) -> None:
        """ Join an IPA or active directory domain

        Create TrueNAS account on remote domain controller (DC) and
        update TrueNAS configuration to reflect settings determined during
        the join process. Requires a valid kerberos ticket for a privileged
        account on the domain because we performing operations on the DC.

        If join fails then TrueNAS will attempt to roll back changes to a
        clean state.

        Args:
            force: Skip the step where we check whether TrueNAS is already
                joined to the domain. Join should not be forced without very
                good reason as this will cause auditing events on the domain
                controller and may disrupt services on the TrueNAS server.

        Returns:
            str - One of DomainJoinResponse strings
        """

        ds_config = self.middleware.call_sync('directoryservices.config')
        ds_type = DSType(ds_config['service_type'])
        domain = ds_config['configuration']['domain']

        if not force:
            if self._test_is_joined(ds_type, domain):
                self.logger.debug(
                    '%s: server is already joined to domain %s',
                    ds_type, domain
                )
                return DomainJoinResponse.ALREADY_JOINED.value

        match ds_type:
            case DSType.AD:
                do_join_fn = self._ad_join
            case DSType.IPA:
                do_join_fn = self._ipa_join
            case _:
                raise CallError(
                    f'{ds_type}: The configured directory service type does not support joining a domain.',
                    errno.EOPNOTSUPP
                )

        do_join_fn(job, ds_config)
        return DomainJoinResponse.PERFORMED_JOIN.value

    def grant_privileges(self, ds_type_str: str, domain: str) -> None:
        ds_type = DSType(ds_type_str)

        if not self._test_is_joined(ds_type, domain):
            raise CallError('TrueNAS is not joined to domain')

        match ds_type:
            case DSType.AD:
                self._ad_grant_privileges(domain)
            case DSType.IPA:
                self._ipa_grant_privileges(domain)
            case _:
                raise ValueError(f'{ds_type}: unexpected directory sevice type')

    def remove_privileges(self, domain: str) -> None:
        if not (priv := self.call_sync2(self.s.privilege.query, [['name', '=', domain]])):
            return

        if priv[0].local_groups:
            self.logger.warning('%s: cannot remove the RBAC privilege for the domain because '
                                'local accounts use the privilege.', domain)
            return

        self.call_sync2(self.s.privilege.delete, priv[0].id)

    @job(lock="directoryservices_join_leave")
    @kerberos_ticket
    def leave_domain(self, job: Job) -> None:
        """ Leave an IPA or active directory domain

        Remove TrueNAS configuration from remote domain controller (DC) and clean
        up local configuration. Requires a valid kerberos ticket for a privileged
        account on the domain because we performing operations on the DC.

        Args:
            None

        Returns:
            None

        Raises:
            CallError - directory service does not support join / leave operations.
                        errno will be set to EOPNOTSUPP
            CallError - the current domain join is not healthy. Configuration was automatically
                        cleared. errno will be set to EFAULT
        """

        ds_config = self.middleware.call_sync('directoryservices.config')
        ds_type = DSType(ds_config['service_type'])

        match ds_type:
            case DSType.AD:
                do_leave_fn = self._ad_leave
                do_cleanup_fn = self._ad_cleanup
            case DSType.IPA:
                do_leave_fn = self._ipa_leave
                do_cleanup_fn = self._ipa_cleanup
            case _:
                raise CallError(
                    f'{ds_type}: The configured directory service type does not support leaving a domain.',
                    errno.EOPNOTSUPP
                )

        domain = ds_config['configuration']['domain']
        self.remove_privileges(domain)
        # Only make actual attempt to leave the domain if we have a valid join
        if self._test_is_joined(ds_type, domain):
            do_leave_fn(job, ds_config)
        else:
            # There's not much we can do to recover from this and so we'll just rip out old configuration
            # server-side and complain to admin that they may need to clean up.
            do_cleanup_fn(job, ds_config)
            raise CallError(
                f'{domain}: The domain join is not healthy. This prevents the TrueNAS server from leaving the domain. '
                'You may need to manually clean up the machine account on the remote domain controller.'
            )

    @job()
    @kerberos_ticket
    def sync_keytab(self, job: Job) -> None:
        ds_config = self.middleware.call_sync('directoryservices.config')
        ds_type = DSType(ds_config['service_type'])

        match ds_type:
            case DSType.AD:
                do_sync_keytab_fn = self._ad_sync_keytab
            case _:
                # TODO: in principle this can also be done on an IPA domain, but implementation
                # will be distinct from AD implementation.
                raise CallError(
                    f'{ds_type}: The configured directory service type does not support keytab sync.',
                    errno.EOPNOTSUPP
                )

        do_sync_keytab_fn(ds_config)
