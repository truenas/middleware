import asyncio
import ipaddress
import os
import subprocess
import time
from typing import Literal

from pydantic import Field, field_validator

from middlewared.alert.source.jbof import JBOFTearDownFailureAlert
from middlewared.api import api_method
from middlewared.api.base import BaseModel, IPv4Address, IPv6Address, IPvAnyAddress, NotRequired
from middlewared.api.current import (
    JBOFCreateArgs,
    JBOFCreateResult,
    JBOFDeleteArgs,
    JBOFDeleteResult,
    JBOFEntry,
    JBOFLicensedArgs,
    JBOFLicensedResult,
    JBOFReapplyConfigArgs,
    JBOFReapplyConfigResult,
    JBOFUpdateArgs,
    JBOFUpdateResult,
)
from middlewared.plugins.jbof.redfish import AsyncRedfishClient, InvalidCredentialsError, RedfishClient
from middlewared.service import CallError, CRUDService, ValidationErrors, job, private
import middlewared.sqlalchemy as sa

from .functions import (
    decode_static_ip,
    get_sys_class_nvme,
    initiator_ip_from_jbof_static_ip,
    initiator_static_ip,
    jbof_static_ip,
    jbof_static_ip_from_initiator_ip,
    static_ip_netmask_int,
    static_ip_netmask_str,
    static_mtu,
)


class StaticIPv4Address(BaseModel):
    address: IPv4Address = NotRequired
    netmask: str = NotRequired
    gateway: IPv4Address = NotRequired

    @field_validator('netmask')
    @classmethod
    def validate_netmask(cls, value: str) -> str:
        if value.isdigit():
            raise ValueError('Please specify expanded netmask, e.g. 255.255.255.128')

        try:
            ipaddress.ip_network(f'1.1.1.1/{value}', strict=False)
        except ValueError:
            raise ValueError('Not a valid netmask')


class StaticIPv6Address(BaseModel):
    address: IPv6Address = NotRequired
    prefixlen: int = Field(ge=1, le=64, default=NotRequired)


class JBOFSetMgmtIPIOMNetwork(BaseModel):
    dhcp: bool = NotRequired
    fqdn: str = NotRequired
    hostname: str = NotRequired
    ipv4_static_addresses: list[StaticIPv4Address] | None = None
    ipv6_static_addresses: list[StaticIPv6Address] | None = None
    nameservers: list[IPvAnyAddress] | None = None


class JBOFSetMgmtIPArgs(BaseModel):
    id: int
    iom: Literal['IOM1', 'IOM2']
    iom_network: JBOFSetMgmtIPIOMNetwork = Field(default_factory=JBOFSetMgmtIPIOMNetwork)
    ethindex: int = 1
    force: bool = False
    check: bool = True


class JBOFSetMgmtIPResult(BaseModel):
    result: None


class JBOFModel(sa.Model):
    __tablename__ = 'storage_jbof'

    id = sa.Column(sa.Integer(), primary_key=True)

    jbof_description = sa.Column(sa.String(120), nullable=True)

    # When performing static (code-based) assignment of data-plane IPs, we
    # want each JBOD to have a deterministic unique index that counts up from
    # zero (without any gaps, which rules out using the id).  This will not be
    # part of the public API.
    jbof_index = sa.Column(sa.Integer(), unique=True)
    jbof_uuid = sa.Column(sa.Text(), nullable=False, unique=True)

    jbof_mgmt_ip1 = sa.Column(sa.String(45), nullable=False)
    jbof_mgmt_ip2 = sa.Column(sa.String(45))
    jbof_mgmt_username = sa.Column(sa.String(120))
    jbof_mgmt_password = sa.Column(sa.EncryptedText())


class JBOFService(CRUDService):

    class Config:
        service = 'jbof'
        datastore = 'storage.jbof'
        datastore_prefix = "jbof_"
        cli_private = True
        role_prefix = 'JBOF'
        entry = JBOFEntry

    # Number of seconds we need to wait for a ES24N to start responding on
    # a newly configured IP
    JBOF_CONFIG_DELAY_SECS = 20

    # Seconds between attempts to connect a JBOF's drives, when retrying. After a JBOF has been
    # unreachable, the host's persistent controllers to it reconnect every 10 seconds, and nvme
    # connect-all fails while the discovery controller is between attempts.
    NVME_CONNECT_RETRY_SECS = 5

    @private
    async def add_index(self, data):
        """Add a private unique index (0-255) to the entry if not already present."""
        if 'index' not in data:
            index = await self.middleware.call('jbof.next_index')
            if index is not None:
                data['index'] = index
            else:
                raise CallError('Could not generate an index.')
        return data

    @private
    async def validate(self, data, schema_name, old=None):
        verrors = ValidationErrors()

        # Check license (error text checked in test_jbof.py)
        license_count = await self.middleware.call("jbof.licensed")
        if license_count == 0:
            verrors.add(f"{schema_name}.mgmt_ip1", "This feature is not licensed")
        else:
            if old is None:
                # We're adding a new JBOF - have we exceeded the license?
                count = await self.middleware.call('jbof.query', [], {'count': True})
                if count >= license_count:
                    verrors.add(f"{schema_name}.mgmt_ip1",
                                f"Already configured the number of licensed emclosures: {license_count}")
        if verrors:
            return verrors, data

        # On create check the RDMA available (error text checked in test_jbof.py)
        if old is None:
            if await self.middleware.call("rdma.get_link_choices") == []:
                if await self.middleware.call("rdma.get_link_choices", True) == []:
                    verrors.add(f"{schema_name}.mgmt_ip1", "No RDMA links are available")
                else:
                    verrors.add(f"{schema_name}.mgmt_ip1", "All RDMA links are configured")
            if verrors:
                return verrors, data

        # Ensure redfish connects to mgmt1 (incl login)
        mgmt_ip1 = data.get('mgmt_ip1')
        if not RedfishClient.is_redfish(mgmt_ip1):
            verrors.add(f"{schema_name}.mgmt_ip1", "Not a redfish management interface")
        else:
            redfish1 = RedfishClient(f'https://{mgmt_ip1}')
            try:
                redfish1.login(data['mgmt_username'], data['mgmt_password'])
                RedfishClient.cache_set(mgmt_ip1, redfish1)
            except InvalidCredentialsError:
                verrors.add(f"{schema_name}.mgmt_username", "Invalid username or password")

        # If mgmt_ip2 was supplied, ensure it matches to the same system as mgmt_ip1
        mgmt_ip2 = data.get('mgmt_ip2')
        if mgmt_ip2:
            if not RedfishClient.is_redfish(mgmt_ip2):
                verrors.add(f"{schema_name}.mgmt_ip2", "Not a redfish management interface")
            else:
                redfish2 = RedfishClient(f'https://{mgmt_ip2}')
                if redfish1.product != redfish2.product:
                    verrors.add(f"{schema_name}.mgmt_ip2", "Product does not match other IP address.")
                if redfish1.uuid != redfish2.uuid:
                    verrors.add(f"{schema_name}.mgmt_ip2", "UUID does not match other IP address.")

        # When adding a new JBOF - do we have a UUID clash?
        if old is None:
            existing_uuids = [d['uuid'] for d in (await self.middleware.call('jbof.query', [], {'select': ['uuid']}))]
            if redfish1.uuid in existing_uuids:
                verrors.add(f"{schema_name}.mgmt_ip1", "Supplied JBOF already in database (UUID)")
            else:
                # Inject UUID
                data['uuid'] = redfish1.uuid

        await self.add_index(data)
        return verrors, data

    @api_method(JBOFCreateArgs, JBOFCreateResult)
    async def do_create(self, data):
        """
        Create a new JBOF.

        This will use the supplied Redfish credentials to configure the data plane on
        the expansion shelf for direct connection to ROCE capable network cards on
        the TrueNAS head unit.

        """
        verrors, data = await self.validate(data, 'jbof_create')
        verrors.check()

        mgmt_ip = data['mgmt_ip1']
        shelf_index = data['index']

        # Everything looks good so far.  Attempt to hardwire the dataplane.
        try:
            await self.middleware.call('jbof.hardwire_dataplane', mgmt_ip, shelf_index, 'jbof_create.mgmt_ip1', verrors)
            if verrors:
                await self.middleware.call('jbof.unwire_dataplane', mgmt_ip, shelf_index)
        except Exception as e:
            self.logger.error('Failed to add JBOF', exc_info=True)
            # Try a cleanup
            try:
                await self.middleware.call('jbof.unwire_dataplane', mgmt_ip, shelf_index)
            except Exception:
                pass
            verrors.add('jbof_create.mgmt_ip1', f'Failed to add JBOF: {e}')
        verrors.check()

        # If the caller just supplied mgmt_ip1, let's fetch mgmt_ip2 to store in the DB
        if data.get('mgmt_ip2') in ['', None]:
            try:
                if ip := await self.middleware.call('jbof.alt_mgmt_ip', mgmt_ip):
                    data['mgmt_ip2'] = ip
                    self.logger.info('Detected additional JBOF mgmt IP %r', ip)
                else:
                    self.logger.warning('Unable to determine additional JBOF mgmt IP')
            except Exception:
                self.logger.warning('Unable to detect additional JBOF mgmt IP', exc_info=True)

        data['id'] = await self.middleware.call(
            'datastore.insert', self._config.datastore, data,
            {'prefix': self._config.datastore_prefix})

        return await self.get_instance(data['id'])

    @api_method(JBOFUpdateArgs, JBOFUpdateResult)
    async def do_update(self, id_, data):
        """
        Update JBOF of ``id``.
        """
        old = await self.get_instance(id_)
        new = old.copy()
        new.update(data)
        verrors, data = await self.validate(new, 'jbof_update', old)
        verrors.check()

        await self.middleware.call(
            'datastore.update', self._config.datastore, id_, new,
            {'prefix': self._config.datastore_prefix})

        # validate() has just cached a client for the new mgmt_ip1 that logged in
        # with the new credentials, so keep that one.
        await self.invalidate_redfish_clients(old, new, keep_mgmt_ip=new['mgmt_ip1'])

        return await self.get_instance(id_)

    @api_method(JBOFDeleteArgs, JBOFDeleteResult)
    async def do_delete(self, id_, force):
        """
        Delete a JBOF by ID.
        """
        # Will make a best-effort un tear down existing connections / wiring
        # To do that we first need to fetch the config.
        data = await self.get_instance(id_)

        try:
            await self.middleware.run_in_thread(self.ensure_redfish_client_cached, data)
        except Exception as e:
            if force:
                # If we have lost communication with the redfish interface for any reason
                # we might still want to proceed with removing the JBOF, even without tearing
                # down the shelf configuration.  However, we wil still want to undo the
                # host configuration.
                self.logger.debug('Unable to ensure redfish client for JBOF %r. Forcing.', data['id'])
            else:
                raise e

        try:
            await self.middleware.call('jbof.unwire_dataplane', data['mgmt_ip1'], data['index'])
        except Exception:
            self.logger.debug('Unable to unwire JBOF @%r', data['mgmt_ip1'])
            await self.call2(self.s.alert.oneshot_create, JBOFTearDownFailureAlert())

        # Now delete the entry
        response = await self.middleware.call('datastore.delete', self._config.datastore, id_)
        return response

    # Used by support team in the event that an IOM is replaced in the field,
    # or a JBOF is reset or replaced, and the JBOF needs to be reconfigured.
    @api_method(JBOFReapplyConfigArgs, JBOFReapplyConfigResult, roles=['JBOF_WRITE'])
    async def reapply_config(self):
        """
        Reapply the JBOF configuration to attached JBOFs.

        If an IOM is replaced in a JBOF, the JBOF's configuration is reset, or the
        JBOF itself is replaced, then it is expected to be configured to have the
        same redfish IP, user & password as was previously the case.

        This API can then be called to configure each JBOF with the expected data-plane
        IP configuration, and then attach NVMe drives. If a JBOF now reports a different
        UUID, the stored UUID is updated to match.

        """
        errors = await self.refresh_uuids()
        errors += await self.middleware.call('jbof.hardwire_shelves')
        verrors = ValidationErrors()
        # The JBOFs have usually been unreachable for a while (see NVME_CONNECT_RETRY_SECS).
        await self.middleware.call('jbof.attach_drives', 'jbof.reapply_config', verrors, 2)
        if errors:
            raise CallError('\n'.join(errors + [error.errmsg for error in verrors]))
        verrors.check()

    @private
    def reported_uuid(self, jbof):
        """
        Return the UUID reported by the shelf at a JBOF's mgmt IPs.

        Logs in to mgmt_ip1 with the stored credentials, and checks that mgmt_ip2 (if any)
        reports the same product and UUID.
        """
        redfish1 = RedfishClient(f'https://{jbof["mgmt_ip1"]}', jbof['mgmt_username'], jbof['mgmt_password'])
        if mgmt_ip2 := jbof['mgmt_ip2']:
            redfish2 = RedfishClient(f'https://{mgmt_ip2}')
            if redfish1.product != redfish2.product:
                raise CallError(f'{mgmt_ip2} reports a different product than {jbof["mgmt_ip1"]}')
            if redfish1.uuid != redfish2.uuid:
                raise CallError(f'{mgmt_ip2} reports a different UUID than {jbof["mgmt_ip1"]}')
        return redfish1.uuid

    @private
    async def refresh_uuids(self):
        """
        Store the UUID each JBOF now reports, if it has changed.

        The shelf at a JBOF's mgmt IPs, reached with its stored credentials, is that JBOF,
        whether its configuration was reset or the shelf was replaced. A UUID that another
        JBOF has, or also reports, is refused. Return an error message for each JBOF that
        can't be checked or updated; those are left unchanged.
        """
        jbofs = await self.middleware.call('jbof.query')
        reported = await asyncio.gather(
            *[self.middleware.run_in_thread(self.reported_uuid, jbof) for jbof in jbofs],
            return_exceptions=True,
        )
        errors = []
        stored = {jbof['uuid'] for jbof in jbofs}
        changed = [uuid for jbof, uuid in zip(jbofs, reported) if isinstance(uuid, str) and uuid != jbof['uuid']]
        for jbof, uuid in zip(jbofs, reported):
            name = f'JBOF {jbof["description"]!r} ({jbof["mgmt_ip1"]})'
            if isinstance(uuid, Exception):
                errors.append(f'{name}: unable to read its UUID: {uuid}')
                continue
            if uuid == jbof['uuid']:
                continue
            if uuid in stored or changed.count(uuid) > 1:
                errors.append(f'{name}: reports UUID {uuid}, which another JBOF has or also reports')
                continue

            new = jbof | {'uuid': uuid}
            await self.middleware.call(
                'datastore.update', self._config.datastore, jbof['id'], new,
                {'prefix': self._config.datastore_prefix})
            self.logger.info('%s: UUID changed from %s to %s', name, jbof['uuid'], uuid)
            await self.invalidate_redfish_clients(jbof, new)

            # The JBOF's enclosure id is its UUID, so a user's label for the enclosure moves with it.
            await self.middleware.call('enclosure.label.move', jbof['uuid'], uuid)
        return errors

    @private
    def get_mgmt_ips(self, mgmt_ip):
        redfish = RedfishClient.cache_get(mgmt_ip)
        return redfish.mgmt_ips()

    @private
    def alt_mgmt_ip(self, mgmt_ip):
        other_mgmt_ips = list(filter(lambda x: x != mgmt_ip, self.get_mgmt_ips(mgmt_ip)))
        for ip in other_mgmt_ips:
            if RedfishClient.is_redfish(ip):
                return ip
        # If unable to talk to one, pick the first one.  Maybe connectivity will be restored later.
        if len(other_mgmt_ips):
            self.logger.info('Unable to validate connectivity to alternate JBOF mgmt IP %r', other_mgmt_ips[0])

    @private
    async def drop_redfish_clients(self, uuids, mgmt_ips):
        """Drop the cached redfish clients for these JBOF UUIDs and mgmt IPs on this controller."""
        for mgmt_ip in mgmt_ips:
            RedfishClient.cache_unset(mgmt_ip)
        for uuid in uuids:
            if rclient := AsyncRedfishClient.cache_unset(uuid):
                try:
                    await rclient.close()
                except Exception:
                    self.logger.debug('Failed to close redfish client for JBOF %r', uuid, exc_info=True)

    @private
    async def invalidate_redfish_clients(self, old, new, keep_mgmt_ip=None):
        """
        Drop the cached redfish clients for a JBOF on both controllers if its mgmt IPs,
        credentials or UUID have changed, so that they are recreated from the new config.

        The client cached for `keep_mgmt_ip` on this controller is kept.
        """
        if all(old[k] == new[k] for k in ('mgmt_ip1', 'mgmt_ip2', 'mgmt_username', 'mgmt_password', 'uuid')):
            return

        uuids = list({old['uuid'], new['uuid']})
        mgmt_ips = list({ip for ip in (old['mgmt_ip1'], old['mgmt_ip2'], new['mgmt_ip1'], new['mgmt_ip2']) if ip})
        await self.drop_redfish_clients(uuids, [ip for ip in mgmt_ips if ip != keep_mgmt_ip])

        if await self.middleware.call('failover.licensed'):
            try:
                await self.middleware.call(
                    'failover.call_remote', 'jbof.drop_redfish_clients', [uuids, mgmt_ips],
                    {'raise_connect_error': False},
                )
            except CallError as e:
                if e.errno != CallError.ENOMETHOD:
                    self.logger.warning('Failed to drop redfish clients on remote node', exc_info=True)
            except Exception:
                self.logger.warning('Failed to drop redfish clients on remote node', exc_info=True)

    @private
    def ensure_redfish_client_cached(self, data):
        """Synchronous function to ensure we have a redfish client in cache."""
        mgmt_ip = data['mgmt_ip1']
        username = data.get('mgmt_username')
        password = data.get('mgmt_password')
        try:
            return RedfishClient.cache_get(mgmt_ip)
        except KeyError:
            # This could take a while to login, etc ... hence synchronous wrapper.
            redfish = RedfishClient(f'https://{mgmt_ip}', username, password)
            RedfishClient.cache_set(mgmt_ip, redfish)
            return redfish

    @api_method(JBOFLicensedArgs, JBOFLicensedResult, roles=['JBOF_READ'])
    async def licensed(self):
        """Return a count of the number of JBOF units licensed."""
        result = 0
        # Do we have a license at all?
        license_ = await self.call2(self.s.truenas.license.info_private)
        if not license_:
            return result

        # Check to see if we're licensed to attach a JBOF
        if license_.enclosures:
            for name, quantity in license_.enclosures.items():
                if name == 'ES24N':
                    result += quantity

        return result

    @api_method(JBOFSetMgmtIPArgs, JBOFSetMgmtIPResult, private=True)
    def set_mgmt_ip(self, id_, iom, data, ethindex, force, check):
        """Change the mamagement IP for a particular IOM"""
        # Fetch the existing JBOF config
        config = self.get_instance__sync(id_)
        config_mgmt_ips = set([config['mgmt_ip1'], config['mgmt_ip2']])

        redfish = self.ensure_redfish_client_cached(config)
        old_iom_mgmt_ips = set(redfish.iom_mgmt_ips(iom))

        if not check:
            if data.get('dhcp'):
                raise CallError('Can not bypass check when setting DHCP')
            try:
                new_static_ip = data.get('ipv4_static_addresses', [])[0]['address']
            except Exception:
                raise CallError('Can not determine new static IP')

            if config['mgmt_ip1'] in old_iom_mgmt_ips:
                ip_to_update = 'mgmt_ip1'
            elif config['mgmt_ip2'] in old_iom_mgmt_ips:
                ip_to_update = 'mgmt_ip2'
            else:
                raise CallError('Can not determine whether updating mgmt_ip1 or mgmt_ip2')

        if not force:
            # Do we need to switch redfish to the other IOM
            if redfish.mgmt_ip() in old_iom_mgmt_ips:
                other_iom = 'IOM2' if iom == 'IOM1' else 'IOM1'
                for mgmt_ip in redfish.iom_mgmt_ips(other_iom):
                    if mgmt_ip in config_mgmt_ips:
                        redfish = self.ensure_redfish_client_cached({'mgmt_ip1': mgmt_ip,
                                                                     'mgmt_username': config['mgmt_username'],
                                                                     'mgmt_password': config['mgmt_password']})
                        break

            if redfish.mgmt_ip() in redfish.iom_mgmt_ips(iom):
                raise CallError('Can not modify IOM network config thru same IOM')

        # Read the existing config via redfish
        uri = f'/redfish/v1/Managers/{iom}/EthernetInterfaces/{ethindex}'
        r = redfish.get(uri)
        if not r.ok:
            raise CallError('Unable to read existing network configuration of {iom}/{ethindex}')
        orig_net_config = r.json()

        newdata = {}
        olddata = {}
        if (dhcp := data.get('dhcp')) is not None:
            newdata.update({'DHCPv4': {'DHCPEnabled': dhcp}})
            olddata.update({'DHCPv4': orig_net_config['DHCPv4']})
        if (fqdn := data.get('fqdn')) is not None:
            newdata.update({'FQDN': fqdn})
            olddata.update({'FQDN': orig_net_config['FQDN']})
        if (hostname := data.get('hostname')) is not None:
            newdata.update({'HostName': hostname})
            olddata.update({'HostName': orig_net_config['HostName']})
        if (ipv4_static_addresses := data.get('ipv4_static_addresses')) is not None:
            newitems = []
            for item in ipv4_static_addresses:
                newitems.append({'Address': item['address'], 'Gateway': item['gateway'], 'SubnetMask': item['netmask']})
            newdata.update({'IPv4StaticAddresses': newitems})
            olddata.update({'IPv4StaticAddresses': orig_net_config['IPv4StaticAddresses']})
        if (ipv6_static_addresses := data.get('ipv6_static_addresses')) is not None:
            newitems = []
            for item in ipv6_static_addresses:
                newitems.append({'Address': item['address'], 'PrefixLength': item['prefixlen']})
            newdata.update({'IPv6StaticAddresses': newitems})
            olddata.update({'IPv6StaticAddresses': orig_net_config['IPv6StaticAddresses']})
        if (nameservers := data.get('nameservers')) is not None:
            newdata.update({'NameServers': nameservers})
            olddata.update({'NameServers': orig_net_config['NameServers']})

        try:
            removed_active = False
            added_active = False
            redfish.post(uri, data=newdata)
            # Give a few seconds for the changes to take effect
            time.sleep(10)
            if check:
                new_iom_mgmt_ips = set(redfish.iom_mgmt_ips(iom))
                if old_iom_mgmt_ips != new_iom_mgmt_ips:
                    # IPs have changed.
                    # 1. Was the IP that changed on one of the stored mgmt_ips
                    for removed_ip in old_iom_mgmt_ips - new_iom_mgmt_ips:
                        if removed_ip in config_mgmt_ips:
                            removed_active = True
                            break
                    if removed_active:
                        for added_ip in new_iom_mgmt_ips - old_iom_mgmt_ips:
                            if RedfishClient.is_redfish(added_ip):
                                added_active = True
                                break
                        if not added_active:
                            raise CallError(f'Unable to access redfish IP on {iom}')
                        # Update the config to reflect the new IP
                        if removed_ip == config['mgmt_ip1']:
                            self.middleware.call_sync(
                                'jbof.update', config['id'], {'mgmt_ip1': added_ip}
                            )
                        else:
                            self.middleware.call_sync(
                                'jbof.update', config['id'], {'mgmt_ip2': added_ip}
                            )
                else:
                    # IPs did not change, still want to test connectivity
                    for ip in config_mgmt_ips:
                        if ip in old_iom_mgmt_ips:
                            if not RedfishClient.is_redfish(ip):
                                raise CallError(f'Unable to access redfish IP {ip}')
            else:
                # check is False ... don't attempt to communicate with the new IP
                # just update the database.
                new = config.copy()
                new.update({ip_to_update: new_static_ip})
                self.middleware.call_sync(
                    'datastore.update', self._config.datastore, config['id'], new,
                    {'prefix': self._config.datastore_prefix}
                )
                self.middleware.call_sync('jbof.invalidate_redfish_clients', config, new)
        except Exception as e:
            self.logger.error(f'Unable to modify mgmt ip for {iom}/{ethindex}', exc_info=True)
            try:
                redfish.post(uri, data=olddata)
            except Exception:
                self.logger.error(f'Unable to restore original mgmt ip for {iom}/{ethindex}', exc_info=True)
            raise e

    @private
    async def next_index(self):
        existing_indices = [d['index'] for d in (await self.middleware.call('jbof.query', [], {'select': ['index']}))]
        for index in range(256):
            if index not in existing_indices:
                return index

    @private
    async def hardwire_dataplane(self, mgmt_ip, shelf_index, schema, verrors):
        """Hardware the dataplane interfaces of the specified JBOF.

        Configure the data plane network interfaces on the JBOF to
        previously determined subnets.

        Then attempt to connect using all the available RDMA capable
        interfaces.
        """
        await self.middleware.call('jbof.hardwire_shelf', mgmt_ip, shelf_index)
        await self.middleware.call('jbof.hardwire_host', mgmt_ip, shelf_index, schema, verrors)
        if not verrors:
            # Some drives may be enumerated by the BMC but absent from the
            # fabric's NVMe-oF discovery log on shelf attach. A per-slot
            # Drive.Reset ForceOff -> On gets them re-registered. Detect
            # (HA-aware: query both controllers' paths) and recover before
            # attach_drives so the kernel sees the full drive set on each
            # controller.
            await self.middleware.call(
                'jbof.recover_missing_drive_slots', mgmt_ip, shelf_index,
            )
            await self.middleware.call('jbof.attach_drives', schema, verrors)

    @private
    def fabric_interface_choices(self, mgmt_ip):
        redfish = RedfishClient.cache_get(mgmt_ip)
        return redfish.fabric_ethernet_interfaces()

    @private
    def fabric_interface_macs(self, mgmt_ip):
        """Return a dict keyed by IP address where the value is the corresponding MAC address."""
        redfish = RedfishClient.cache_get(mgmt_ip)
        macs = {}
        for uri in self.fabric_interface_choices(mgmt_ip):
            netdata = redfish.get_uri(uri)
            for address in netdata['IPv4Addresses']:
                macs[address['Address']] = netdata['MACAddress']
        return macs

    @private
    def hardwire_shelf(self, mgmt_ip, shelf_index):
        redfish = RedfishClient.cache_get(mgmt_ip)
        shelf_interfaces = redfish.fabric_ethernet_interfaces()

        # Let's record the link status for each interface
        up_before = set()
        for uri in shelf_interfaces:
            status = redfish.link_status(uri)
            if status == 'LinkUp':
                up_before.add(uri)

        # Modify all the interfaces
        for (eth_index, uri) in enumerate(shelf_interfaces):
            address = jbof_static_ip(shelf_index, eth_index)
            redfish.configure_fabric_interface(uri, address, static_ip_netmask_str(address), mtusize=static_mtu())

        # Wait for all previously up interfaces to come up again
        up_after = set()
        retries = 0
        while retries < JBOFService.JBOF_CONFIG_DELAY_SECS and up_before - up_after:
            for uri in up_before:
                if uri not in up_after:
                    status = redfish.link_status(uri)
                    if status == 'LinkUp':
                        up_after.add(uri)
            time.sleep(1)
            retries += 1
        if up_before - up_after:
            self.logger.debug('Timed-out waiting for interfaces to come up')
            # Allow this to continue as we still might manage to ping it.
        else:
            self.logger.debug('Configured JBOF #%r', shelf_index)

    @private
    async def hardwire_shelves(self):
        """Apply the expected datapath IPs to all configured shelves, and return the failures."""
        failures = []
        jbofs = await self.middleware.call('jbof.query')
        if jbofs:
            exceptions = await asyncio.gather(
                *[self.middleware.call('jbof.hardwire_shelf', jbof['mgmt_ip1'], jbof['index']) for jbof in jbofs],
                return_exceptions=True
            )
            for jbof, exc in zip(jbofs, exceptions):
                if isinstance(exc, Exception):
                    failures.append(f'JBOF {jbof["description"]!r} ({jbof["mgmt_ip1"]}): failed to hardwire: {exc}')
                else:
                    self.logger.info('Successfully hardwired JBOF %r (index %r)', jbof['description'], jbof['index'])

            if failures:
                self.logger.error(f'Failure hardwiring JBOFs: {", ".join(failures)}')
        return failures

    @private
    def unwire_shelf(self, mgmt_ip):
        redfish = RedfishClient.cache_get(mgmt_ip)
        for uri in redfish.fabric_ethernet_interfaces():
            redfish.configure_fabric_interface(uri, '0.0.0.0', '255.255.255.0', True, mtusize=1500)

    @private
    async def hardwire_host(self, mgmt_ip, shelf_index, schema, verrors):
        """Discover which direct links exist to the specified expansion shelf."""
        # See how many interfaces are available on the expansion shelf
        shelf_ip_to_mac = await self.middleware.call('jbof.fabric_interface_macs', mgmt_ip)

        # Setup a dict with the expected IP pairs
        shelf_ip_to_host_ip = {}
        for idx, _ in enumerate((await self.middleware.call('jbof.fabric_interface_choices', mgmt_ip))):
            shelf_ip_to_host_ip[jbof_static_ip(shelf_index, idx)] = initiator_static_ip(shelf_index, idx)

        # Let's check that we have the expected hardwired IPs on the shelf
        if set(shelf_ip_to_mac) != set(shelf_ip_to_host_ip):
            # This should not happen
            verrors.add(schema, 'JBOF does not have expected IPs.'
                        f'Expected: {shelf_ip_to_host_ip}, has: {shelf_ip_to_mac}')
            return

        if await self.middleware.call('failover.licensed'):
            # HA system
            if not await self.middleware.call('failover.remote_connected'):
                verrors.add(schema, 'Unable to contact other TrueNAS HA controller')
                return

            this_node = await self.middleware.call('failover.node')
            if this_node == 'MANUAL':
                verrors.add(schema, 'Unable to determine this controllers position in chassis')
                return

            # PLAT-1056: if any node fails to wire up after the first pass,
            # parallel-reset both IOM fabric cards once and retry. The reset
            # is hoisted to this level (and run a single time) so both HA
            # nodes see the same fresh card state when they re-verify.
            for outer_pass in (1, 2):
                results = await asyncio.gather(
                    *[self.hardwire_node(node, shelf_index, shelf_ip_to_mac) for node in ('A', 'B')]
                )
                if all(results) or outer_pass == 2:
                    break
                await self._reset_both_fabric_cards(mgmt_ip)
            for (node, connected_shelf_ips) in zip(('A', 'B'), results):
                if not connected_shelf_ips:
                    # Failed to connect any IPs => error
                    verrors.add(schema, f'Unable to communicate with the expansion shelf (node {node})')
                    return
                elif len(connected_shelf_ips) > 1:
                    # Too many connections exist (currently do not support multipath)
                    verrors.add(schema, f'Too many connections wired to the expansion shelf (node {node})')
                    return
                self.logger.debug('Configured node %r: %r', node, connected_shelf_ips)
        else:
            # PLAT-1056: same retry-with-reset pattern for the single-node case.
            for outer_pass in (1, 2):
                connected_shelf_ips = await self.hardwire_node('', shelf_index, shelf_ip_to_mac)
                if connected_shelf_ips or outer_pass == 2:
                    break
                await self._reset_both_fabric_cards(mgmt_ip)
            if not connected_shelf_ips:
                # Failed to connect any IPs => error
                verrors.add(schema, 'Unable to communicate with the expansion shelf')
                return
            elif len(connected_shelf_ips) > 1:
                # Too many connections exist (currently do not support multipath)
                verrors.add(schema, 'Too many connections wired to the expansion shelf')
                return
            self.logger.debug('Configured node: %r', connected_shelf_ips)

    @private
    def reset_fabric_card(self, mgmt_ip, iom_num):
        """POST GracefulRestart to the fabric card on the given IOM.

        Blocks until the BMC reports the restart has completed (~28s). Default
        Redfish client timeout is 10s, so an explicit 90s timeout is used here.
        Returns True on success, False on failure.
        """
        uri = f'/redfish/v1/Chassis/IOM{iom_num}/NetworkAdapters/1/Actions/Oem/VikingEnterpriseSolutions.Reset'
        try:
            r = RedfishClient.cache_get(mgmt_ip).post(
                uri, data={'ResetType': 'GracefulRestart'}, timeout=90,
            )
        except Exception:
            self.logger.warning(
                'Failed to reset IOM%d fabric card', iom_num, exc_info=True,
            )
            return False
        if not r.ok:
            self.logger.warning(
                'Reset IOM%d fabric card returned HTTP %d', iom_num, r.status_code,
            )
            return False
        return True

    @private
    async def _reset_both_fabric_cards(self, mgmt_ip):
        """Parallel GracefulRestart of both IOM fabric cards. Used by
        hardwire_host to recover from PLAT-1056 between retry passes.

        Empirically, BMCs return HTTP 200 from the GracefulRestart action
        before the fabric data plane is fully ready to answer ARP / NDP.
        Sleep 30s after the resets complete to let the data plane settle
        before the caller retries hardwire_node.
        """
        self.logger.info('Resetting both IOM fabric cards and retrying')
        await asyncio.gather(
            self.middleware.call('jbof.reset_fabric_card', mgmt_ip, 1),
            self.middleware.call('jbof.reset_fabric_card', mgmt_ip, 2),
            return_exceptions=True,
        )
        await asyncio.sleep(30)

    @private
    def list_drive_slots_with_endpoints(self, mgmt_ip):
        """Return {slot_id: NQN} for every Enabled drive the BMC reports.

        Uses Redfish $expand to fetch the whole collection in a single GET.
        """
        try:
            coll = RedfishClient.cache_get(mgmt_ip).get_uri(
                '/redfish/v1/Chassis/2U24/Drives?$expand=.'
            )
        except Exception:
            self.logger.warning('Could not list drives from BMC', exc_info=True)
            return {}
        result = {}
        for drive in coll.get('Members', []):
            if (drive.get('Status') or {}).get('State') != 'Enabled':
                continue
            slot_id = drive.get('Id')
            endpoints = (drive.get('Links') or {}).get('Endpoints') or []
            if endpoints and slot_id:
                nqn = endpoints[0].get('@odata.id', '').rsplit('/', 1)[-1]
                if nqn:
                    result[slot_id] = nqn
        return result

    @private
    def reset_drive_slot(self, mgmt_ip, slot_id, reset_type):
        """POST Drive.Reset for a specific slot.

        reset_type must be 'ForceOff' or 'On'. The BMC serializes ForceOff
        requests at ~2.3s/slot regardless of issue order, so an explicit
        timeout is required.
        """
        uri = f'/redfish/v1/Chassis/2U24/Drives/{slot_id}/Actions/Drive.Reset'
        try:
            r = RedfishClient.cache_get(mgmt_ip).post(
                uri, data={'ResetType': reset_type}, timeout=60,
            )
        except Exception:
            self.logger.warning(
                'Drive.Reset %s on slot %s failed', reset_type, slot_id, exc_info=True,
            )
            return False
        if not r.ok:
            self.logger.warning(
                'Drive.Reset %s on slot %s returned HTTP %d',
                reset_type, slot_id, r.status_code,
            )
            return False
        return True

    @private
    async def query_missing_drive_slots(self, mgmt_ip, jbof_ips):
        """Run nvme discover from this host against each of the given fabric
        IPs and return the sorted list of slot IDs whose NQN is missing from
        at least one path's discovery log.

        Each controller in an HA pair only has working RDMA routes to its own
        configured initiator-IP set, so this method must be invoked separately
        on each controller (locally + via failover.call_remote for the peer).
        """
        if isinstance(jbof_ips, str):
            jbof_ips = [jbof_ips]
        if not jbof_ips:
            return []
        expected = await self.middleware.run_in_thread(
            self.list_drive_slots_with_endpoints, mgmt_ip,
        )
        if not expected:
            return []
        missing = set()
        for ip in jbof_ips:
            try:
                proc = await asyncio.create_subprocess_exec(
                    'nvme', 'discover', '-t', 'rdma', '-a', ip, '-s', '4420',
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                )
            except Exception:
                self.logger.warning(
                    'nvme discover against %s failed to spawn during drive recovery check',
                    ip, exc_info=True,
                )
                continue
            try:
                out, _ = await asyncio.wait_for(proc.communicate(), timeout=30)
            except asyncio.TimeoutError:
                self.logger.warning(
                    'nvme discover against %s timed out during drive recovery check', ip,
                )
                try:
                    proc.kill()
                    await proc.wait()
                except ProcessLookupError:
                    pass
                continue
            except Exception:
                self.logger.warning(
                    'nvme discover against %s failed during drive recovery check',
                    ip, exc_info=True,
                )
                continue
            advertised = set()
            for line in out.decode(errors='replace').splitlines():
                line = line.strip()
                if line.startswith('subnqn:'):
                    advertised.add(line.split(':', 1)[1].strip())
            for slot, nqn in expected.items():
                if nqn not in advertised:
                    missing.add(slot)
        return sorted(missing, key=lambda s: int(s) if s.isdigit() else s)

    @private
    async def recover_missing_drive_slots(self, mgmt_ip, shelf_index):
        """If a drive is present in Redfish but its NQN is not advertised in
        the fabric's NVMe-oF discovery log on ANY controller's path,
        power-cycle the slot to get the fabric to re-register it.

        HA-aware: queries discover from both controllers' configured RDMA
        paths, unions the missing-NQN set, then issues Drive.Reset once per
        slot (the reset is global and helps every path).

        Returns the number of slots recovered.
        """
        # Local controller's jbof_ips
        local_ips = []
        for iface in await self.middleware.call('rdma.interface.query'):
            val = decode_static_ip(iface['address'])
            if val and val[0] == shelf_index:
                local_ips.append(jbof_static_ip_from_initiator_ip(iface['address']))
        missing = set(
            await self.middleware.call('jbof.query_missing_drive_slots', mgmt_ip, local_ips)
        )
        # Remote controller's jbof_ips (HA)
        if await self.middleware.call('failover.licensed'):
            try:
                remote_ifaces = await self.middleware.call(
                    'failover.call_remote', 'rdma.interface.query',
                )
                remote_ips = []
                for iface in remote_ifaces:
                    val = decode_static_ip(iface['address'])
                    if val and val[0] == shelf_index:
                        remote_ips.append(jbof_static_ip_from_initiator_ip(iface['address']))
                if remote_ips:
                    remote_missing = await self.middleware.call(
                        'failover.call_remote', 'jbof.query_missing_drive_slots',
                        [mgmt_ip, remote_ips],
                    )
                    missing.update(remote_missing)
            except CallError as e:
                if e.errno != CallError.ENOMETHOD:
                    self.logger.warning(
                        'Failed to query missing drive slots on remote node', exc_info=True,
                    )
            except Exception:
                self.logger.warning(
                    'Failed to query missing drive slots on remote node', exc_info=True,
                )
        if not missing:
            return 0
        slots = sorted(missing, key=lambda s: int(s) if s.isdigit() else s)
        self.logger.info(
            'jbof: %d drive(s) absent from fabric NVMe-oF discovery on at '
            'least one controller path (slots %s) — power-cycling to recover',
            len(slots), ','.join(slots),
        )
        # BMC serializes ForceOff requests; issue sequentially.
        forceoff_failed = []
        on_failed = []
        for slot in slots:
            if not await self.middleware.call('jbof.reset_drive_slot', mgmt_ip, slot, 'ForceOff'):
                forceoff_failed.append(slot)
        for slot in slots:
            if not await self.middleware.call('jbof.reset_drive_slot', mgmt_ip, slot, 'On'):
                on_failed.append(slot)
        # Let the fabric re-register the slots.
        await asyncio.sleep(30)
        failed_slots = sorted(
            set(forceoff_failed) | set(on_failed),
            key=lambda s: int(s) if s.isdigit() else s,
        )
        if failed_slots:
            self.logger.warning(
                'jbof: Drive.Reset failed on %d of %d slot(s): %s',
                len(failed_slots), len(slots), ','.join(failed_slots),
            )
        return len(slots) - len(failed_slots)

    @private
    async def hardwire_node(self, node, shelf_index, shelf_ip_to_mac, skip_ips=[]):
        localnode = not node or node == await self.middleware.call('failover.node')
        # Next see what RDMA-capable links are available on the host
        # Also setup a map for frequent use below
        if localnode:
            links = await self.middleware.call('rdma.get_link_choices')
        else:
            try:
                links = await self.middleware.call('failover.call_remote', 'rdma.get_link_choices')
            except CallError as e:
                if e.errno != CallError.ENOMETHOD:
                    raise
                self.logger.warning('Cannot hardwire remote node')
                return []

        # First check to see if any interfaces that were previously configured
        # for this shelf are no longer applicable (they might have been moved to
        # a different port on the JBOF).
        connected_shelf_ips = set()
        dirty = False
        configured_interfaces = await self.middleware.call('rdma.interface.query')
        configured_interface_names = [interface['ifname'] for interface in configured_interfaces
                                      if interface['node'] == node]
        for interface in configured_interfaces:
            if node and node != interface['node']:
                continue
            host_ip = interface['address']
            shelf_ip = jbof_static_ip_from_initiator_ip(host_ip)
            value = decode_static_ip(host_ip)
            if value and value[0] == shelf_index:
                # This is supposed to be connected to our shelf.  Check connectivity.
                if await self.middleware.call('rdma.interface.ping', node, interface['ifname'],
                                              shelf_ip, shelf_ip_to_mac[shelf_ip]):
                    # This config looks good, keep it.
                    connected_shelf_ips.add(shelf_ip)
                    if node:
                        self.logger.info(f'Validated existing link on node {node}: {host_ip} -> {shelf_ip}')
                    else:
                        self.logger.info(f'Validated existing link: {host_ip} -> {shelf_ip}')
                else:
                    self.logger.info('Removing RDMA interface that cannot connect to JBOF')
                    await self.middleware.call('rdma.interface.delete', interface['id'])
                    dirty = True
        for shelf_ip in shelf_ip_to_mac:
            if shelf_ip in connected_shelf_ips or shelf_ip in skip_ips:
                continue
            # Try each remaining interface
            if dirty:
                configured_interfaces = await self.middleware.call('rdma.interface.query')
                configured_interface_names = [interface['ifname'] for interface in configured_interfaces
                                              if interface['node'] == node]
                dirty = False
            for link in links:
                ifname = link['rdma']
                if ifname not in configured_interface_names:
                    host_ip = initiator_ip_from_jbof_static_ip(shelf_ip)
                    payload = {
                        'ifname': ifname,
                        'address': host_ip,
                        'prefixlen': static_ip_netmask_int(),
                        'mtu': static_mtu(),
                        'check': {'ping_ip': shelf_ip,
                                  'ping_mac': shelf_ip_to_mac[shelf_ip]}
                    }
                    if node:
                        payload['node'] = node
                    if await self.middleware.call('rdma.interface.create', payload):
                        dirty = True
                        connected_shelf_ips.add(shelf_ip)
                        # break out of the ifname loop
                        if node:
                            self.logger.info(f'Created link on node {node}: {host_ip} -> {shelf_ip}')
                        else:
                            self.logger.info(f'Created link: {host_ip} -> {shelf_ip}')
                        break
        return list(connected_shelf_ips)

    @private
    async def attach_drives(self, schema, verrors, retries=0):
        """
        Attach drives from all configured JBOF expansion shelves.

        A failed connect is tried again up to `retries` times, NVME_CONNECT_RETRY_SECS apart.
        """
        if await self.middleware.call('failover.licensed'):
            # HA system
            if not await self.middleware.call('failover.remote_connected'):
                verrors.add(schema, 'Unable to contact other TrueNAS HA controller')
                return

            this_node = await self.middleware.call('failover.node')
            if this_node == 'MANUAL':
                verrors.add(schema, 'Unable to determine this controllers position in chassis')
                return

            await asyncio.gather(*[self.attach_drives_to_node(node, retries) for node in ('A', 'B')])
        else:
            await self.attach_drives_to_node('', retries)

    @private
    async def attach_drives_to_node(self, node, retries=0):
        localnode = not node or node == await self.middleware.call('failover.node')
        configured_interfaces = await self.middleware.call('rdma.interface.query')
        for interface in configured_interfaces:
            if interface['node'] != node:
                continue
            jbof_ip = jbof_static_ip_from_initiator_ip(interface['address'])
            for attempt in range(retries + 1):
                try:
                    await self._nvme_connect_on_node(jbof_ip, localnode)
                    break
                except CallError:
                    if attempt == retries:
                        raise
                    self.logger.info(
                        '%s: failed to connect NVMe drives, retrying in %d seconds',
                        jbof_ip, self.NVME_CONNECT_RETRY_SECS,
                    )
                    await asyncio.sleep(self.NVME_CONNECT_RETRY_SECS)

    async def _nvme_connect_on_node(self, jbof_ip, localnode):
        if localnode:
            await self.middleware.call('jbof.nvme_connect', jbof_ip)
        else:
            try:
                await self.middleware.call('failover.call_remote', 'jbof.nvme_connect', [jbof_ip])
            except CallError as e:
                if e.errno != CallError.ENOMETHOD:
                    raise

    @private
    def nvme_connect(self, ip, nr_io_queues=16):
        command = ['nvme', 'connect-all', '-t', 'rdma', '-a', ip, '--persistent', '-i', f'{nr_io_queues}']
        ret = subprocess.run(command, capture_output=True)
        if ret.returncode:
            error = ret.stderr.decode() if ret.stderr else ret.stdout.decode()
            if not error:
                error = 'No error message reported'
            self.logger.debug('Failed to execute command: %r with error: %r', " ".join(command), error)
            raise CallError(f'Failed connect NVMe disks: {error}')
        return True

    @private
    def nvme_disconnect(self, ips):
        """Iterate through all nvme devices that have a transport protocol
        of RDMA and disconnect from this host"""
        nqns = []
        for nvme, info in get_sys_class_nvme().items():
            if info['transport_protocol'] == 'rdma' and any(ip == info['transport_address'] for ip in ips):
                nqns.append(info['subsysnqn'])

        len_nqns = len(nqns)
        if len_nqns > 0:
            self.logger.debug('Disconnecting %r NQNs', len_nqns)
            command = ['nvme', 'disconnect', '-n', ','.join(nqns)]
            ret = subprocess.run(command, capture_output=True)
            if ret.returncode:
                error = ret.stderr.decode() if ret.stderr else ret.stdout.decode()
                if not error:
                    error = 'No error message reported'
                raise CallError(f'Failed disconnect NVMe disks: {error}')

    @private
    async def shelf_interface_count(self, mgmt_ip):
        try:
            return len(await self.middleware.call('jbof.fabric_interface_choices', mgmt_ip))
        except Exception:
            # Really only expect 4, but we'll over-estimate for now, as we check them anyway
            return 6

    @private
    async def unwire_host(self, mgmt_ip, shelf_index):
        """Unware the dataplane interfaces of the specified JBOF."""
        possible_host_ips = []
        possible_shelf_ips = []
        shelf_interface_count = await self.shelf_interface_count(mgmt_ip)
        # If shelf_interface_count is e.g. 4 then we want to iterate over [0,1,2,3]
        for eth_index in range(shelf_interface_count):
            possible_host_ips.append(initiator_static_ip(shelf_index, eth_index))
            possible_shelf_ips.append(jbof_static_ip(shelf_index, eth_index))

        # Disconnect NVMe disks
        try:
            if await self.middleware.call('failover.licensed'):
                # HA system
                try:
                    await asyncio.gather(
                        self.middleware.call('jbof.nvme_disconnect', possible_shelf_ips),
                        self.middleware.call('failover.call_remote', 'jbof.nvme_disconnect', [possible_shelf_ips])
                    )
                except CallError as e:
                    if e.errno != CallError.ENOMETHOD:
                        raise
                    # If other controller is not updated to include this method then nothing to tear down
            else:
                await self.middleware.call('jbof.nvme_disconnect', possible_shelf_ips)
        except Exception:
            # Log the exception, but continue to cleanup RDMA interfaces
            self.logger.error('Failed to disconnect NVMe disks', exc_info=True)

        # Disconnect interfaces
        for interface in await self.middleware.call('rdma.interface.query', [['address', 'in', possible_host_ips]]):
            await self.middleware.call('rdma.interface.delete', interface['id'])

    @private
    async def unwire_dataplane(self, mgmt_ip, shelf_index):
        """Unware the dataplane interfaces of the specified JBOF."""
        await self.middleware.call('jbof.unwire_host', mgmt_ip, shelf_index)
        await self.middleware.call('jbof.unwire_shelf', mgmt_ip)

    @private
    async def configure(self):
        interfaces = await self.middleware.call('rdma.interface.configure')

        for interface in interfaces:
            jbof_ip = jbof_static_ip_from_initiator_ip(interface['address'])
            await self.middleware.call('jbof.nvme_connect', jbof_ip)

    @private
    async def configure_jbof(self, node, shelf_index):
        """Bring up a particular previously-configured JBOF on this node."""
        possible_host_ips = []
        jbof_ips = []

        # Seeing as we're just going to be using possible_host_ips to filter a DB query,
        # don't bother checking with the JBOF for its shelf_interface_count ... just
        # assume a ridiculously high number (12) instead, so we interate over [0,1,11]
        shelf_interface_count = 12
        for eth_index in range(shelf_interface_count):
            possible_host_ips.append(initiator_static_ip(shelf_index, eth_index))

        # First bring up the interfaces on this host
        interfaces = await self.middleware.call('rdma.interface.query', [['address', 'in', possible_host_ips],
                                                                         ['node', '=', node]])
        for interface in interfaces:
            await self.middleware.call('rdma.interface.local_configure_interface',
                                       interface['ifname'],
                                       interface['address'],
                                       interface['prefixlen'],
                                       interface['mtu'])
            jbof_ips.append(jbof_static_ip_from_initiator_ip(interface['address']))
            self.logger.debug(f'Configured {interface["address"]} for NVMe/RoCE')

        # Next do the NVMe connect
        # Include some retry code, but expect it won't get used.
        retries = 5
        while retries:
            retries -= 1
            # Note that we iterate over a COPY of jbof_ips so that we can remove items
            for jbof_ip in jbof_ips[:]:
                try:
                    await self.middleware.call('jbof.nvme_connect', jbof_ip)
                    jbof_ips.remove(jbof_ip)
                    self.logger.debug(f'Connected NVMe/RoCE: {jbof_ip}')
                except CallError:
                    if retries:
                        self.logger.info(f'Failed to connect to {jbof_ip}, will retry')
                        await asyncio.sleep(1)
                    else:
                        raise
            if not jbof_ips:
                return

    @private
    def load_modules(self):
        if not os.path.exists('/dev/nvme-fabrics'):
            subprocess.run(['modprobe', 'nvme_rdma'])

    @private
    @job(lock='configure_job')
    async def configure_job(self, job, reload_fenced=False):
        """Bring up any previously configured JBOF NVMe/RoCE configuration.

        Each JBOF will be brought up in parallel.

        Result will be a dict with keys 'failed' (boolean) and 'message' (str).
        """
        job.set_progress(0, 'Configure RDMA interfaces')
        failed = False

        if await self.middleware.call('failover.licensed'):
            node = await self.middleware.call('failover.node')
        else:
            node = ''

        jbofs = await self.middleware.call('jbof.query')
        if not jbofs:
            err = 'No JBOFs need to be configured'
            job.set_progress(100, err)
            return {'failed': failed, 'message': err}

        # Just in case this hasn't already been loaded.
        await self.middleware.call('jbof.load_modules')

        # Bring up the JBOFs in parallel.
        exceptions = await asyncio.gather(
            *[self.configure_jbof(node, jbof['index']) for jbof in jbofs],
            return_exceptions=True
        )
        failures = []
        for exc in exceptions:
            if isinstance(exc, Exception):
                failures.append(str(exc))

        # Report progress so far.
        if reload_fenced:
            percent_available = 90
        else:
            percent_available = 100
        if failures:
            # We know all_count is > 0 because of the return above.
            all_count = len(jbofs)
            fail_count = len(failures)
            percent = (percent_available * (all_count - fail_count)) // all_count
            err = f'Failure connecting {fail_count} JBOFs: {", ".join(failures)}'
            self.logger.error(err)
            job.set_progress(percent, err)
            failed = True
        else:
            percent = percent_available
            err = 'Completed boot-time bring up of NVMe/RoCE'
            job.set_progress(percent, err)

        # Reload fenced if requested
        if reload_fenced and (await self.middleware.call('failover.fenced.run_info'))['running']:
            try:
                await self.middleware.call('failover.fenced.signal', {'reload': True})
                self.logger.debug('Reloaded fenced')
                job.set_progress(percent + 10, err + ', reloaded fenced')
            except Exception:
                self.logger.error('Unhandled exception reloading fenced', exc_info=True)
                job.set_progress(percent, err + ', failed to reload fenced')
                failed = True
        else:
            job.set_progress(percent + 10, err)

        # This gets returned as the job.result
        return {'failed': failed, 'message': err}


async def _clear_reboot_alerts(middleware, event_type, args):
    await middleware.call2(middleware.services.alert.oneshot_delete, 'JBOFTearDownFailure', None)


async def setup(middleware):
    # Deliberately do NOT handle the case where the system is already
    # ready, as we only want the following to occur after a boot, not
    # on a middlwared restart.
    middleware.event_subscribe("system.ready", _clear_reboot_alerts)
