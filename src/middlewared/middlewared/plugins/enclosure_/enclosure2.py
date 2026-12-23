# Copyright (c) - iXsystems Inc. dba TrueNAS
#
# Licensed under the terms of the TrueNAS Enterprise License Agreement
# See the file LICENSE.IX for complete terms and conditions
from concurrent.futures import ThreadPoolExecutor
import errno
from threading import Lock

from truenas_pyenclosure.bays import has_name
from truenas_pyenclosure.errors import JbofError, LightRefusedError, NoLightError, NotFoundError
from truenas_pyenclosure.identify import set_identify
from truenas_pyenclosure.jbof import open_jbof, resolve_jbof
from truenas_pyenclosure.platforms import CONTROLLERS, JBODS, SesBays
from truenas_pyenclosure.resolve import resolve
from truenas_pyenclosure.snapshot import rdma_drives, take_snapshot
from truenas_pyipmi.errors import IpmiError

from middlewared.api import api_method
from middlewared.api.current import Enclosure2Entry, Enclosure2SetSlotStatusArgs, Enclosure2SetSlotStatusResult
from middlewared.service import Service, filterable_api_method, private
from middlewared.service_exception import CallError, ValidationError
from middlewared.utils.filter_list import filter_list

from .enclosure_entry import make_entry, make_jbof_entry

# The lights of several bays can be in one register of the BMC, so only one light can change at a time.
LIGHT_LOCK = Lock()
# The name of each SES device that a system or a JBOD of ours can have
SES_NAMES = frozenset(
    name
    for group in (*(group for entry in CONTROLLERS for group in entry.bays), *(entry.bays for entry in JBODS))
    if isinstance(group, SesBays)
    for name in group.names
)


def open_stored_jbof(jbof):
    """Open the JBOF of a row of `jbof.query`. Nothing is kept, so a new password or address works at once."""
    addresses = [ip for ip in (jbof['mgmt_ip1'], jbof['mgmt_ip2']) if ip]
    return open_jbof(addresses, jbof['mgmt_username'], jbof['mgmt_password'])


def set_jbof_light(jbof, slot, on):
    """Turn the identify light of a bay on or off. `jbof` is a row of `jbof.query`."""
    try:
        open_stored_jbof(jbof).set_identify(slot, on=on)
    except NotFoundError:
        raise ValidationError('enclosure2.set_slot_status', f'Slot {slot} not found in enclosure')
    except JbofError as e:
        raise CallError(f'Failed to change the light of slot {slot}: {e}') from e


class Enclosure2Service(Service):

    class Config:
        cli_private = True

    # Clients ask for the enclosures all the time, so each problem is logged only when it is new
    logged_problems: frozenset[str] = frozenset()

    def __init__(self, middleware):
        super().__init__(middleware)
        # The kind of the error that was logged last for each JBOF. Its text is not always the same, because the two
        # controllers of a JBOF can answer in any order.
        self.logged_jbof_errors = {}

    @private
    def read_enclosures(self):
        """Return the enclosures of this system without the JBOFs, and the product name in DMI."""
        snapshot = take_snapshot()
        system = resolve(snapshot)
        problems = frozenset(system.problems) | {
            f'{i.address}: unknown enclosure {i.vendor} {i.product}'
            for i in system.unused_devices if not has_name(i, SES_NAMES)
        }
        for problem in sorted(problems - self.logged_problems):
            self.logger.warning('enclosure: %s', problem)
        self.logged_problems = problems
        return system.enclosures, snapshot.product_name

    @private
    def read_jbof(self, jbof):
        """Return the entry of one JBOF, or None when it cannot be read."""
        uuid = jbof['uuid']
        try:
            capture = open_stored_jbof(jbof).read()
            # The id is the stored UUID, because the user knows the JBOF by it. The JBOF can report a different one.
            enclosure = resolve_jbof(capture, rdma_drives(), identifier=uuid)
        except (JbofError, OSError) as e:
            if self.logged_jbof_errors.get(uuid) is not type(e):
                self.logger.warning('Failed to read JBOF %r: %s', jbof['description'], e)
            self.logged_jbof_errors[uuid] = type(e)
            return None
        self.logged_jbof_errors.pop(uuid, None)
        return make_jbof_entry(enclosure, capture.identifier)

    @private
    def map_jbof(self, jbofs=None):
        """Return the entries of the JBOFs that can be read. The JBOF alert compares them with `jbof.query`."""
        if jbofs is None:
            jbofs = self.middleware.call_sync('jbof.query')
        if not jbofs:
            return []
        with ThreadPoolExecutor(len(jbofs)) as executor:
            return [entry for entry in executor.map(self.read_jbof, jbofs) if entry is not None]

    @api_method(Enclosure2SetSlotStatusArgs, Enclosure2SetSlotStatusResult, roles=['ENCLOSURE_WRITE'])
    def set_slot_status(self, data):
        """Set enclosure bay number ``slot`` to ``status`` for ``enclosure_id``."""
        enclosure_id, slot = data['enclosure_id'], data['slot']
        enclosures = ()
        if self.middleware.call_sync('truenas.is_ix_hardware'):
            enclosures, _ = self.read_enclosures()

        enclosure = next((i for i in enclosures if i.identifier == enclosure_id), None)
        if enclosure is None:
            for jbof in self.middleware.call_sync('jbof.query'):
                if jbof['uuid'] == enclosure_id:
                    return set_jbof_light(jbof, slot, data['status'] == 'ON')
            raise ValidationError('enclosure2.set_slot_status', f'Enclosure with id: {enclosure_id} not found')

        bay = next((i for i in enclosure.bays if i.number == slot), None)
        if bay is None:
            raise ValidationError('enclosure2.set_slot_status', f'Slot {slot} not found in enclosure')

        try:
            with LIGHT_LOCK:
                set_identify(bay, on=data['status'] == 'ON')
        except NoLightError:
            raise ValidationError('enclosure2.set_slot_status', f'Slot {slot} does not support identification')
        except LightRefusedError:
            # The other controller of an F-series system can be allowed to change the light
            if self.middleware.call_sync('failover.licensed'):
                return self.middleware.call_sync(
                    'failover.call_remote', 'enclosure2.set_slot_status', [data], {'raise_connect_error': False}
                )
        except (IpmiError, OSError) as e:
            raise CallError(
                f'Failed to change the light of slot {slot}: {e}', getattr(e, 'errno', None) or errno.EFAULT
            ) from e

    @filterable_api_method(roles=['ENCLOSURE_READ'], item=Enclosure2Entry)
    def query(self, filters, options):
        """Query detected enclosures on TrueNAS hardware.

        Returns an array of enclosure objects representing the head unit (controller)
        and any attached JBODs or JBOFs. Each entry contains hardware identification,
        physical layout information, and per-slot element details including disk
        mappings and status.

        .. note::
            This method only returns results on TrueNAS-sold hardware.
            An empty array is returned on generic or non-TrueNAS systems.

        Results are sorted with controller enclosures first, then by enclosure ID.

        Examples:

        Query all enclosures::

            []

        Query only the controller (head unit)::

            [
                [["controller", "=", true]]
            ]

        Query a specific enclosure by ID::

            [
                [["id", "=", "5b0bd6d1a30714bf"]],
                {"get": true}
            ]
        """
        if not self.middleware.call_sync('truenas.is_ix_hardware'):
            # this feature is only available on hardware that ix sells
            return []

        enclosures, product_name = self.read_enclosures()
        entries = [make_entry(i, product_name) for i in enclosures]
        entries.extend(self.map_jbof())

        # this is a user-provided string to label the enclosures, if the user hasn't
        # provided a label then we'll fill in the info with whatever is in the "name" key
        labels = self.middleware.call_sync('enclosure.label.get_all')
        for i in entries:
            i['label'] = labels.get(i['id']) or i['name']

        entries.sort(key=lambda i: (not i['controller'], i['id']))
        return filter_list(entries, filters, options)
