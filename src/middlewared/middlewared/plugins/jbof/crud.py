import asyncio

from truenas_pyenclosure.errors import JbofError, LoginError
from truenas_pyenclosure.jbof import ShelfCapture

from middlewared.alert.source.jbof import JBOFTearDownFailureAlert
from middlewared.api import api_method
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
from middlewared.service import CallError, CRUDService, ValidationErrors, private
import middlewared.sqlalchemy as sa

from .functions import open_shelf, read_ports, read_shelf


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

        # Ensure that the shelf answers at each mgmt IP (incl login)
        shelf1, shelf2 = await self.read_mgmt_ips(data)
        if isinstance(shelf1, LoginError):
            verrors.add(f"{schema_name}.mgmt_username", "Invalid username or password")
        elif isinstance(shelf2, LoginError):
            verrors.add(f"{schema_name}.mgmt_ip2", "Invalid username or password")
        for field, shelf in (("mgmt_ip1", shelf1), ("mgmt_ip2", shelf2)):
            if isinstance(shelf, JbofError) and not isinstance(shelf, LoginError):
                verrors.add(f"{schema_name}.{field}", f"Not a redfish management interface: {shelf}")

        # If mgmt_ip2 was supplied, ensure it matches to the same system as mgmt_ip1
        if isinstance(shelf1, ShelfCapture) and isinstance(shelf2, ShelfCapture):
            if shelf1.model != shelf2.model:
                verrors.add(f"{schema_name}.mgmt_ip2", "Product does not match other IP address.")
            if shelf1.identifier != shelf2.identifier:
                verrors.add(f"{schema_name}.mgmt_ip2", "UUID does not match other IP address.")

        # When adding a new JBOF - do we have a UUID clash?
        if old is None and isinstance(shelf1, ShelfCapture):
            existing_uuids = [d['uuid'] for d in (await self.middleware.call('jbof.query', [], {'select': ['uuid']}))]
            if shelf1.identifier in existing_uuids:
                verrors.add(f"{schema_name}.mgmt_ip1", "Supplied JBOF already in database (UUID)")
            else:
                # Inject UUID
                data['uuid'] = shelf1.identifier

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

        # Everything looks good so far.  Attempt to hardwire the dataplane.
        try:
            await self.middleware.call('jbof.hardwire_dataplane', data, 'jbof_create.mgmt_ip1', verrors)
            if verrors:
                await self.middleware.call('jbof.unwire_dataplane', data)
        except Exception as e:
            self.logger.error('Failed to add JBOF', exc_info=True)
            # Try a cleanup
            try:
                await self.middleware.call('jbof.unwire_dataplane', data)
            except Exception:
                pass
            verrors.add('jbof_create.mgmt_ip1', f'Failed to add JBOF: {e}')
        verrors.check()

        # If the caller just supplied mgmt_ip1, let's fetch mgmt_ip2 to store in the DB
        if data.get('mgmt_ip2') in ['', None]:
            try:
                if ip := await self.middleware.call('jbof.alt_mgmt_ip', data):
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
            await self.middleware.run_in_thread(read_ports, data)
        except Exception as e:
            if force:
                # If we have lost communication with the shelf for any reason
                # we might still want to proceed with removing the JBOF, even without tearing
                # down the shelf configuration.  However, we wil still want to undo the
                # host configuration.
                self.logger.debug('Unable to read the shelf of JBOF %r: %s. Forcing.', data['id'], e)
            else:
                raise CallError(f'Unable to read the shelf: {e}') from e

        try:
            await self.middleware.call('jbof.unwire_dataplane', data)
        except Exception:
            self.logger.debug('Unable to unwire JBOF @%r', data['mgmt_ip1'], exc_info=True)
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
    async def read_mgmt_ips(self, jbof):
        """
        Read the shelf at mgmt_ip1 and at mgmt_ip2 separately, because both must reach the same shelf.

        Return what each one says about itself, or the reason why it cannot be read. The second one is None if there
        is no mgmt_ip2.
        """
        mgmt_ips = [ip for ip in (jbof['mgmt_ip1'], jbof.get('mgmt_ip2')) if ip]
        shelves = await asyncio.gather(*[self.middleware.run_in_thread(read_shelf, jbof, ip) for ip in mgmt_ips])
        return shelves if len(shelves) == 2 else [*shelves, None]

    @private
    async def reported_uuid(self, jbof):
        """
        Return the UUID reported by the shelf at a JBOF's mgmt IPs.

        Logs in to mgmt_ip1 and mgmt_ip2 (if any) with the stored credentials, and checks that both report the same
        product and UUID.
        """
        shelf1, shelf2 = await self.read_mgmt_ips(jbof)
        for shelf in (shelf1, shelf2):
            if isinstance(shelf, JbofError):
                raise shelf
        if shelf2 is not None:
            if shelf1.model != shelf2.model:
                raise CallError(f'{jbof["mgmt_ip2"]} reports a different product than {jbof["mgmt_ip1"]}')
            if shelf1.identifier != shelf2.identifier:
                raise CallError(f'{jbof["mgmt_ip2"]} reports a different UUID than {jbof["mgmt_ip1"]}')
        return shelf1.identifier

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
            *[self.reported_uuid(jbof) for jbof in jbofs],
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

            # The JBOF's enclosure id is its UUID, so a user's label for the enclosure moves with it.
            await self.middleware.call('enclosure.label.move', jbof['uuid'], uuid)
        return errors

    @private
    def alt_mgmt_ip(self, jbof):
        """Return another mgmt IP that the shelf has, if it answers there."""
        other_mgmt_ips = [ip for ip in open_shelf(jbof).management_addresses() if ip != jbof['mgmt_ip1']]
        for ip in other_mgmt_ips:
            try:
                open_shelf(jbof | {'mgmt_ip1': ip, 'mgmt_ip2': None})
                return ip
            except JbofError:
                continue
        if other_mgmt_ips:
            self.logger.info('Unable to validate connectivity to alternate JBOF mgmt IP %r', other_mgmt_ips[0])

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

    @private
    async def next_index(self):
        existing_indices = [d['index'] for d in (await self.middleware.call('jbof.query', [], {'select': ['index']}))]
        for index in range(256):
            if index not in existing_indices:
                return index


async def _clear_reboot_alerts(middleware, event_type, args):
    await middleware.call2(middleware.services.alert.oneshot_delete, 'JBOFTearDownFailure', None)


async def setup(middleware):
    # Deliberately do NOT handle the case where the system is already
    # ready, as we only want the following to occur after a boot, not
    # on a middlwared restart.
    middleware.event_subscribe("system.ready", _clear_reboot_alerts)
