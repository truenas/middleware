from base64 import b64decode
import errno
import subprocess

import wbclient

from middlewared.api.base import validate
from middlewared.api.current import ServiceOptions
from middlewared.plugins.idmap_.idmap_winbind import WBClient
from middlewared.service_exception import CallError, MatchNotFound
from middlewared.utils.directoryservices.ad import get_domain_info
from middlewared.utils.directoryservices.ad_constants import (
    MACHINE_ACCOUNT_KT_NAME,
    MAX_SERVER_TIME_OFFSET,
)
from middlewared.utils.directoryservices.constants import DEF_SVC_OPTS
from middlewared.utils.directoryservices.credential import get_time_advice, kinit_with_cred, with_time_advice
from middlewared.utils.directoryservices.health import (
    ADHealthCheckFailReason,
    ADHealthError,
)
from middlewared.utils.directoryservices.krb5 import clear_samba_keytabs, kdc_saf_cache_get, krb5ccache
from middlewared.utils.directoryservices.krb5_conf import KRB5Conf
from middlewared.utils.directoryservices.krb5_constants import (
    PERSISTENT_KEYRING_PREFIX,
    KRB_LibDefaults,
)
from middlewared.utils.directoryservices.krb5_error import KRB5ErrCode, KRB5Error

# NTSTATUS strings embedded in a WBC_ERR_AUTH_ERROR message from wbcPingDc2 that
# plausibly indicate a bad/missing secrets.tdb machine-account secret. The
# message format is set by samba/nsswitch/py_wbclient.c:540 as
# "...error code was {NT_STATUS_*} (0x...)". Other ping_dc failure modes
# (transport timeouts, downgrade detection, RPC plumbing) cannot be refined by
# rerunning a kinit, so we skip the expensive password test for those. See
# samba/source3/winbindd/winbindd_cm.c (cm_connect_netlogon) and
# samba/libcli/auth/netlogon_creds_cli.c for the originating call sites.
_AUTH_NTSTATUS_SUGGEST_BAD_SECRET = frozenset({
    'NT_STATUS_ACCESS_DENIED',
    'NT_STATUS_CANT_ACCESS_DOMAIN_INFO',
    'NT_STATUS_NO_TRUST_LSA_SECRET',
    'NT_STATUS_NO_TRUST_SAM_ACCOUNT',
})


class ADHealthMixin:

    def _test_machine_account_password(
        self,
        kdc: str,
        account_password: bytes
    ) -> None:
        """
        Validate that our machine account password can be used to kinit
        """
        ds_config = self.middleware.call_sync('directoryservices.config')
        netbiosname = self.middleware.call_sync('smb.config')['netbiosname']
        domain = ds_config['kerberos_realm'] or ds_config['configuration']['domain']

        # Write temporary krb5.conf targeting kdc. Since this is a health check we
        # don't want to introduce a server affinity. Mirror the AD-specific defaults
        # the system krb5.conf uses (NAS-138687) so the test runs under equivalent rules.
        krbconf = KRB5Conf()
        krbconf.add_libdefaults({
            str(KRB_LibDefaults.DEFAULT_REALM): domain.upper(),
            str(KRB_LibDefaults.DNS_LOOKUP_REALM): 'false',
            str(KRB_LibDefaults.FORWARDABLE): 'true',
            str(KRB_LibDefaults.DEFAULT_CCACHE_NAME): PERSISTENT_KEYRING_PREFIX + '%{uid}',
            str(KRB_LibDefaults.RDNS): 'false',
            str(KRB_LibDefaults.DNS_CANONICALIZE_HOSTNAME): 'false',
        })
        krbconf.add_realms([{
            'realm': domain.upper(),
            'primary_kdc': None,
            'admin_server': [],
            'kdc': [kdc],
            'kpasswd_server': [],
        }])
        krbconf.write()

        cred = {
            'credential_type': 'KERBEROS_USER',
            'username': f'{netbiosname}$',
            'password': b64decode(account_password).decode(),
        }

        try:
            try:
                kinit_with_cred(cred, ccache=krb5ccache.TEMP.value)
            except CallError as exc:
                if exc.errno != errno.ENOENT:
                    raise

                # This is a spurious error raised because of issues with python-gssapi
                # kinit_with_cred attempts to return details from the generated ccache.
                # We get a CallError with ENOENT if the kinit was *successful* but the
                # subsequent attempt to read the ccache failed. This happens periodically
                # during the health check and is hard to predict. Since the error occurs
                # after a successful kinit, we can safely ignore here because the goal
                # is to simply validate credentials.
                pass
        finally:
            # remove our ticket and restore the system krb5.conf even if kinit raised
            # KRB5Error -- otherwise the temporary minimal config remains as the system
            # krb5.conf and pollutes downstream operations until the next unrelated
            # kerberos regeneration triggers.
            try:
                self.middleware.call_sync('kerberos.kdestroy', {'ccache': 'TEMP'})
            except Exception:
                # This ccache path is not world-readable and so worst-case we have an
                # extra file on tmpfs
                self.logger.debug('Failed to destroy temporary ccache', exc_info=True)

            # regenerate krb5.conf
            self.middleware.call_sync('etc.generate', 'kerberos')

    def _recover_keytab(self) -> None:
        """
        TrueNAS administrator has deleted the active directory machine account
        keytab. We can most likely recover it using the stored secrets in Samba's
        secrets.tdb file.
        """
        self.logger.warning('Attempting to recover from missing machine account keytab')
        clear_samba_keytabs()
        # Use net command to build a kerberos keytab from our stored secrets
        results = subprocess.run(['net', 'ads', 'keytab', 'create'], check=False, capture_output=True)
        if results.returncode != 0:
            raise CallError(
                f'Failed to generate kerberos keytab from stored secrets: {results.stderr.decode()}'
            )

        self.middleware.call_sync('kerberos.keytab.store_ad_keytab')
        self.logger.warning('Recovered from missing machine account keytab')

    def _recover_secrets(self) -> None:
        """
        The secrets.tdb file is missing or lacks an entry for our server. We keep a backup
        copy of this in our database. Restore the old one and attempt to kinit with the
        credentials it contains.
        """
        self.logger.warning('Attempting to recover from broken or missing AD secrets file')
        ds_config = self.middleware.call_sync('directoryservices.config')
        smb_config = self.middleware.call_sync('smb.config')

        if not self.middleware.call_sync('directoryservices.secrets.restore', smb_config['netbiosname']):
            raise CallError(
                'File containing AD machine account password has been removed without a viable '
                'candidate for restoration. Full rejoin of active directory will be required.'
            )

        domain_info = get_domain_info(ds_config['configuration']['domain'])
        machine_pass = self.middleware.call_sync(
            'directoryservices.secrets.get_machine_secret',
            smb_config['workgroup']
        )

        # Prefer the KDC pinned in the SAF cache (set during bind / last successful kinit) over
        # whatever libads picks now -- this avoids an RDNS lookup against potentially shaky domain
        # DNS and keeps us talking to the same DC across recovery operations.
        # Only the IP is usable as a krb5 kdc= override; hostnames are not.
        saf_entry = kdc_saf_cache_get()
        kdc_override = (saf_entry and saf_entry.get('ip')) or domain_info['kdc_server']

        try:
            self._test_machine_account_password(kdc_override, machine_pass)
        except KRB5Error as krberr:
            match krberr.krb5_code:
                case KRB5ErrCode.KRB5KDC_ERR_C_PRINCIPAL_UNKNOWN:
                    faulted_reason = (
                        f"The domain controller at {kdc_override} said that the "
                        "TrueNAS computer account does not exist. This happened after the "
                        "TrueNAS server tried to recover the secret from a saved backup. "
                        "This means that the TrueNAS account was deleted or that the domain "
                        "controllers do not agree about the list of computer accounts. "
                        "You may need to re-join TrueNAS to Active Directory. "
                    )
                case KRB5ErrCode.KRB5KDC_ERR_PREAUTH_FAILED:
                    faulted_reason = (
                        f"The domain controller at {kdc_override} said that the "
                        "TrueNAS computer account credentials are not valid. This means that "
                        "saved credentials on TrueNAS do not match the credentials expected by "
                        "the domain controller. This can happen if the TrueNAS configuration was "
                        "restored from a backup, if the domain controllers in the domain do "
                        "not agree about the credentials, or if someone changed the TrueNAS "
                        "credentials through an unsupported method. You may need to re-join "
                        "TrueNAS to Active Directory."
                    )
                case None:
                    # Not a krb5 error (for example EDQUOT storing the ticket), so not evidence
                    # of a bad secret.
                    raise
                case _:
                    faulted_reason = f'Failed to validate stored credential: {krberr.errmsg}'

            raise ADHealthError(ADHealthCheckFailReason.AD_SECRET_INVALID, faulted_reason)

        self.logger.warning('Recovered from broken or missing AD secrets file')

    def _recover_ad(self, error: ADHealthError) -> None:
        """
        Attempt to recover from an ADHealthError that was raised during
        our health check.
        """
        match error.reason:
            case ADHealthCheckFailReason.AD_KEYTAB_INVALID:
                self._recover_keytab()
            case ADHealthCheckFailReason.AD_SECRET_FILE_MISSING:
                self._recover_secrets()
            case ADHealthCheckFailReason.AD_SECRET_ENTRY_MISSING:
                self._recover_secrets()
            case ADHealthCheckFailReason.AD_NETLOGON_FAILURE:
                # It's possible that our smb.conf has incorrect
                # information in it. We'll try to regenerate the config
                # file and the restart winbindd for good measure
                self.middleware.call_sync('etc.generate', 'smb')
            case ADHealthCheckFailReason.WINBIND_STOPPED:
                # pick up winbind restart below
                pass
            case ADHealthCheckFailReason.WINBIND_STALE_LOCAL_SID:
                # Reconcile the on-disk SID before the restart below. A bare restart only
                # heals the case where secrets.tdb already holds the configured SID and only
                # winbindd's in-memory copy is stale; if secrets.tdb itself is stale, winbindd
                # would re-read the stale value and the check would fault again every cycle.
                # smb.set_system_sid rewrites secrets.tdb from the configured SID (a no-op
                # when it already matches), so the restart below always converges.
                self.middleware.call_sync('smb.set_system_sid')
            case _:
                # not recoverable
                raise error from None

        self.call_sync2(
            self.s.service.control, 'RESTART', 'idmap', validate(ServiceOptions, DEF_SVC_OPTS)
        ).wait_sync(raise_error=True)

    def _health_check_ad(self):
        """
        Perform basic health checks for AD connection.

        This method is called periodically from our alert framework.
        """

        # We should validate some basic AD configuration before the common
        # kerberos health checks. This will expose issues with clock slew
        # and invalid stored machine account passwords
        config = self.middleware.call_sync('directoryservices.config')
        try:
            domain_info = get_domain_info(config['configuration']['domain'])
        except Exception:
            domain_info = None

        smb_config = self.middleware.call_sync('smb.config')
        workgroup = smb_config['workgroup']

        if domain_info:
            # Either clock may be the one ahead, so the offset can be negative
            if abs(domain_info['server_time_offset']) > MAX_SERVER_TIME_OFFSET:
                faulted_reason = with_time_advice(
                    'Time offset from Active Directory domain exceeds maximum '
                    'permitted value. This may indicate an NTP misconfiguration.',
                    get_time_advice(self.middleware),
                )
                raise ADHealthError(
                    ADHealthCheckFailReason.NTP_EXCESSIVE_SLEW,
                    faulted_reason
                )

        try:
            machine_pass = self.middleware.call_sync('directoryservices.secrets.get_machine_secret', workgroup)
        except FileNotFoundError:
            # our secrets.tdb file has been deleted for some reason
            # unfortunately sometimes users do this when trying to debug issues
            faulted_reason = (
                'File containing Active Directory machine account password is missing from server.'
            )
            raise ADHealthError(
                ADHealthCheckFailReason.AD_SECRET_FILE_MISSING,
                faulted_reason
            )
        except MatchNotFound:
            faulted_reason = (
                'Active Directory secrets file lacks an entry for this TrueNAS server.'
            )
            raise ADHealthError(
                ADHealthCheckFailReason.AD_SECRET_ENTRY_MISSING,
                faulted_reason
            )

        try:
            self.middleware.call_sync('kerberos.keytab.query', [
                ['name', '=', MACHINE_ACCOUNT_KT_NAME]
            ], {'get': True})
        except MatchNotFound:
            faulted_reason = (
                'Machine account keytab is absent from TrueNAS configuration.'
            )
            raise ADHealthError(
                ADHealthCheckFailReason.AD_KEYTAB_INVALID,
                faulted_reason
            )

        # Now check that winbindd is started

        if not self.call_sync2(self.s.service.started, 'idmap'):
            try:
                self.call_sync2(
                    self.s.service.control, 'START', 'idmap', validate(ServiceOptions, DEF_SVC_OPTS)
                ).wait_sync(raise_error=True)
            except CallError as e:
                faulted_reason = str(e.errmsg)
                raise ADHealthError(
                    ADHealthCheckFailReason.WINBIND_STOPPED,
                    faulted_reason
                )

        # Winbind is running and so we can check our netlogon connection
        # First open the libwbclient handle. This should in theory never fail.
        try:
            ctx = WBClient()
        except Exception as e:
            faulted_reason = str(e)
            raise ADHealthError(
                ADHealthCheckFailReason.AD_WBCLIENT_FAILURE,
                faulted_reason
            )

        # winbindd captures the local SAM domain SID from secrets.tdb when it starts.
        # If the SID changes under a running winbindd (for example via `net setlocalsid`
        # during an HA failover), its domain list no longer matches what the SAMR/passdb
        # layer accepts and group token expansion fails with NT_STATUS_NO_SUCH_DOMAIN.
        # Restarting winbindd rebuilds the domain list.
        db_sid = self.middleware.call_sync('datastore.config', 'services.cifs')['cifs_SID']
        if not db_sid:
            # No configured server SID to compare against. Deliberately avoid
            # smb.local_server_sid() here: with no stored SID it synthesizes (and on the
            # active controller persists) a random SID, which would both corrupt the stored
            # value from a health check and guarantee a spurious mismatch against winbindd.
            # A directory-services-enabled server always has this set, so treat its absence
            # as a skip, not a fault.
            self.logger.warning(
                'Local server SID is not set in configuration; skipping stale local SID check.'
            )
        else:
            try:
                wb_local_sid = ctx.domain_info(smb_config['netbiosname'])['sid']
            except Exception:
                # Unable to determine winbindd's view of the local SAM domain. This is
                # ambiguous (for example a transient winbind hiccup) so we don't force a
                # restart on it -- log and let the remaining checks proceed.
                self.logger.warning(
                    'Failed to retrieve local SAM domain information from winbindd', exc_info=True
                )
            else:
                if wb_local_sid != db_sid:
                    raise ADHealthError(
                        ADHealthCheckFailReason.WINBIND_STALE_LOCAL_SID,
                        f'winbindd reports local SAM domain SID [{wb_local_sid}] but the configured '
                        f'server SID is [{db_sid}]. This indicates the local server SID was changed '
                        'while winbindd was running.'
                    )

        # If needed we can replace `ping_dc()` with `check_trust()`
        # for now we're defaulting to lower-cost test unless it gives
        # false reports of being up
        try:
            ctx.ping_dc()
        except wbclient.WBCError as e:
            netlogon_err = str(e)

            # Only refine the diagnosis by running a kinit against the DC when the
            # winbind error is plausibly caused by an incorrect machine-account
            # secret. _test_machine_account_password rewrites /etc/krb5.conf and
            # forces an etc.generate kerberos in finally -- running it on every
            # ping_dc failure (e.g. transport timeouts, DC unreachable, schannel
            # downgrade) is just churn since rerunning a kinit against the same
            # KDC reproduces the same failure with no diagnostic value.
            is_auth_error = (
                getattr(e, 'error_code', None) == wbclient.WBC_ERR_AUTH_ERROR
            )
            suggests_bad_secret = is_auth_error and any(
                s in netlogon_err for s in _AUTH_NTSTATUS_SUGGEST_BAD_SECRET
            )

            if suggests_bad_secret and domain_info:
                # Prefer the KDC pinned in the SAF cache (set during bind / last
                # successful kinit) over whatever libads picks now -- avoids RDNS
                # lookups in domains with broken or partial reverse DNS, and keeps
                # us talking to the same DC across health-check runs. Only the IP
                # is usable as a krb5 kdc= override; hostnames are not.
                saf_entry = kdc_saf_cache_get()
                kdc_override = (saf_entry and saf_entry.get('ip')) or domain_info['kdc_server']
                try:
                    self._test_machine_account_password(kdc_override, machine_pass)
                except KRB5Error as krberr:
                    if krberr.krb5_code is KRB5ErrCode.KRB5KDC_ERR_PREAUTH_FAILED:
                        self.logger.warning(
                            'Machine account password validation failed after '
                            'netlogon ping reported %s', netlogon_err, exc_info=True,
                        )
                        raise ADHealthError(
                            ADHealthCheckFailReason.AD_SECRET_INVALID,
                            'Stored machine account secret is invalid. This may '
                            'indicate that the machine account password was reset '
                            'in Active Directory without corresponding changes '
                            'being made to the TrueNAS server configuration.'
                        )
                    # Other KRB5 errors don't pin the diagnosis to "secret invalid";
                    # fall through and report the original netlogon failure.
                except CallError:
                    # Spurious password-test failure (e.g. the python-gssapi ENOENT
                    # bug or a network blip on the temp kinit). Don't override the
                    # netlogon diagnosis with a less-actionable inner error.
                    self.logger.debug(
                        'Password-test refinement after netlogon failure raised '
                        'CallError; falling through to AD_NETLOGON_FAILURE',
                        exc_info=True,
                    )

            raise ADHealthError(
                ADHealthCheckFailReason.AD_NETLOGON_FAILURE,
                netlogon_err,
            )
        except Exception as e:
            # libwbclient is expected to always raise WBCError, but if it ever
            # surfaces something else (e.g. corrupted handle, ImportError-derived
            # AttributeError, packaging mismatch) we must still produce a structured
            # ADHealthError for the alert framework. Skip the refinement -- we
            # cannot trust the message structure to drive the NTSTATUS allowlist.
            self.logger.warning(
                'Unexpected non-WBCError from ping_dc', exc_info=True,
            )
            raise ADHealthError(
                ADHealthCheckFailReason.AD_NETLOGON_FAILURE,
                str(e),
            )
