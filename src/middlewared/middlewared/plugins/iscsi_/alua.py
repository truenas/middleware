import asyncio
from collections import defaultdict
import itertools

from middlewared.api.base import validate
from middlewared.api.current import ServiceOptions
from middlewared.plugins.fc.utils import wwn_as_colon_hex
from middlewared.service import Service, job
from middlewared.service_exception import MatchNotFound
from middlewared.utils import run
from middlewared.utils.iscsi.constants import ISCSIMODE

from .utils import delete_scsi_disk

CHUNK_SIZE = 20
RETRY_SECONDS = 5
SLOW_RETRY_SECONDS = 30
HA_TARGET_SETTLE_SECONDS = 10
GET_UNIT_STATE_SECONDS = 2
RELOAD_REMOTE_QUICK_RETRIES = 10
STANDBY_ENABLE_DEVICES_RETRIES = 10
REMOTE_RELOAD_LONG_DELAY_SECS = 300
SCST_MISSING_LOG_INTERVAL = 30
# Delays before retrying the final STANDBY reload if the SCST configuration failed to apply.
# E.g. FC NPIV targets cannot be created until their parent port has logged into the fabric,
# which has been seen to take up to ~5s after the port's target mode enable returns.
# After the initial backoff, keep retrying every STANDBY_RELOAD_SLOW_RETRY_SECONDS.
STANDBY_RELOAD_RETRY_DELAYS = (5, 10, 20, 30)
STANDBY_RELOAD_SLOW_RETRY_SECONDS = 60


class iSCSITargetAluaService(Service):
    """
    Support iSCSI ALUA configuration.

    The ALUA mechanism is based up DLM support baked into SCST, along with other
    potions of middleware (dlm, iscsi.targets, etc ) to handle the coordination
    between the two nodes in a HA pair.  This is performed in response to
    cluster_mode being set on target extents.

    However, when a LARGE number of extents(/targets) are present it becomes
    impractical to leave/enter lockspaces on scst startup.

    To avoid this, SCST on the ACTIVE will start without cluster_mode being
    set on extents.  Likewise on the STANDBY node, so the targets there will be
    present but disabled.  However, the STANDBY will then initiate a job to
    (gradually) enable cluster_mode on the ACTIVE and react.
    """
    class Config:
        private = True
        namespace = 'iscsi.alua'

    # See HA_PROPAGATE in event.py.  Only required when running command
    # on MASTER, and don't want it to propagate.
    HA_PROPAGATE = {'ha_propagate': False}

    def __init__(self, middleware):
        super().__init__(middleware)
        self.enabled = set()
        self.standby_starting = False
        self.standby_alua_ready = False
        self.standby_skip_cluster_mode = False
        self._recheck_ready_done = False

        # standby_write_empty_config will be used to control whether the
        # STANDBY node initially writes a minimal scst.conf
        # We initialize it to None here, as we could just be restarting
        # middleware, then in the getter it will query the state of
        # the iscsitarget to decide what the initial value should be
        self._standby_write_empty_config = None

    async def before_start(self):
        if await self.middleware.call('iscsi.global.lio_enabled'):
            return
        self.standby_skip_cluster_mode = True
        if await self.middleware.call('iscsi.global.alua_enabled'):
            if await self.middleware.call('failover.status') == 'BACKUP':
                self._standby_write_empty_config = True
                await self.middleware.call('etc.generate', 'scst')

    async def after_start(self):
        if await self.middleware.call('iscsi.global.lio_enabled'):
            return
        if await self.middleware.call('iscsi.global.alua_enabled'):
            if await self.middleware.call('failover.status') == 'BACKUP':
                await self.middleware.call('iscsi.alua.standby_after_start')

    async def before_stop(self):
        if await self.middleware.call('iscsi.global.lio_enabled'):
            return
        self.standby_starting = False

    async def after_stop(self):
        if await self.middleware.call('iscsi.global.lio_enabled'):
            return
        self.standby_skip_cluster_mode = True
        if await self.middleware.call('failover.status') == 'BACKUP':
            # Good hygiene
            self._standby_write_empty_config = True
            await self.middleware.call('etc.generate', 'scst')

    async def standby_enable_devices(self, devices):
        await self.middleware.call('iscsi.target.login_ha_targets')
        extents = await self.middleware.call('iscsi.extent.logged_in_extents')
        asked = set(devices)
        if extents and devices and asked.issubset(set(extents)):
            if not self.standby_starting:
                # standby_after_start was abandoned while we were logging in
                return False
            tochange = [extents[name] for name in devices]
            await self.middleware.call('iscsi.scst.set_devices_cluster_mode', tochange, 1)
            # We could expose the targets as we go along, but will just wait until the end.
            # await (await self.middleware.call('service.control', 'RELOAD', 'iscsitarget')).wait(raise_error=True)
            return True
        else:
            return False

    async def standby_write_empty_config(self, value=None):
        if value is not None:
            self._standby_write_empty_config = value
        if self._standby_write_empty_config is None:
            if await self.call2(self.s.service.get_unit_state, 'iscsitarget') == 'active':
                self._standby_write_empty_config = False
            else:
                self._standby_write_empty_config = True
        return self._standby_write_empty_config

    async def become_active(self):
        self.logger.debug('Becoming active upon failover event starting')
        config = await self.middleware.call('iscsi.global.config')
        iqn_basename = config['basename']
        thisnode = await self.middleware.call('failover.node')

        # extents: dict[id] : {id, name, path, type, serial}
        extents = {ext['id']: ext for ext in await self.middleware.call(
            'iscsi.extent.query',
            [['enabled', '=', True], ['locked', '=', False]],
            {'select': ['name', 'id', 'path', 'type', 'serial']},
        )}

        # targets: dict[id]: {'name': name, 'mode': mode}
        targets = {t['id']: t for t in await self.middleware.call('iscsi.target.query',
                                                                  [],
                                                                  {'select': ['id', 'name', 'mode']})}

        # fcports: dict[id]: [wwpn, ...] (a target may be mapped to several FC ports)
        key = 'wwpn_b' if thisnode == 'B' else 'wwpn'
        fcports = defaultdict(list)
        for t in await self.middleware.call('fcport.query'):
            if t['target'] is not None:
                fcports[t['target']['id']].append(t[key])

        assocs = await self.middleware.call('iscsi.targetextent.query')

        # If we have NOT completed standby_after_start then we cannot just
        # become ready, instead we will need to restart iscsitarget
        if not self.standby_alua_ready:
            self.logger.debug('STANDBY node was not yet ready, skip become_active shortcut')
            rjob = await self.call2(
                self.s.service.control,
                'RESTART',
                'iscsitarget',
                validate(ServiceOptions, self.HA_PROPAGATE)
            )
            await rjob.wait(raise_error=True)
            self.logger.debug('iscsitarget restarted')
            return

        await self.middleware.call('iscsi.scst.enable_async_lun_replace')
        self.logger.debug('Updating LUNs')
        scst_prstate_save = config.get('mode') == ISCSIMODE.SCST_DLM_PRSTATE_SAVE

        for assoc in assocs:
            extent_id = assoc['extent']
            if extent_id in extents:
                target_id = assoc['target']
                if target_id in targets:
                    target_name = targets[target_id]['name']
                    target_mode = targets[target_id]['mode']
                    extent_name = extents[extent_id]['name']
                    extent_type = extents[extent_id]['type']
                    # If the extent is FILE, then call activate_extent
                    # (bind_alua_state not set by default)
                    if extent_type == 'FILE':
                        if not await self.middleware.call(
                            'iscsi.scst.activate_extent',
                            extent_name,
                            extent_type,
                            extents[extent_id]['path']
                        ):
                            self.logger.warning('become_active: failed to activate FILE extent %r', extent_name)
                    if target_mode in ['ISCSI', 'BOTH']:
                        iqn = f'{iqn_basename}:{target_name}'
                        await self.middleware.call('iscsi.scst.replace_iscsi_lun',
                                                   iqn,
                                                   extent_name,
                                                   assoc['lunid'],
                                                   scst_prstate_save)
                    if target_mode in ['FC', 'BOTH']:
                        # Repeating the pr_state copy for each port (and after iSCSI for BOTH) is safe: every
                        # port's LUN still points at the same old device, and PR OUT is rejected while transitioning.
                        for fcport_wwpn in fcports.get(target_id, []):
                            if wwpn := wwn_as_colon_hex(fcport_wwpn):
                                try:
                                    await self.middleware.call('iscsi.scst.replace_fc_lun',
                                                               wwpn,
                                                               extent_name,
                                                               assoc['lunid'],
                                                               scst_prstate_save)
                                except Exception:
                                    self.logger.error('become_active: failed to replace LUN %r on FC port %r '
                                                      'for extent %r', assoc['lunid'], wwpn, extent_name,
                                                      exc_info=True)
        self.logger.debug('Updated LUNs')
        await self.middleware.call('iscsi.scst.set_node_optimized', thisnode)
        self.logger.debug('Switched optimized node')

    async def check_luns(self):
        try:

            _active_targets = await self.middleware.call('iscsi.target.active_targets')
            _active_iqns = await self.middleware.call('iscsi.target.active_ha_iqns')
            _logged_in_iqns = await self.middleware.call('iscsi.target.logged_in_iqns')

            # Let's ensure that _active_targets has IQNs with all required LUNs
            for _targetname, _lundict in _active_targets.items():
                if _iqn := _active_iqns.get(_targetname):
                    # Check that the LUNs match expected
                    _luns_present_set = {int(dev.split(":")[-1]) for dev in _logged_in_iqns.get(_iqn, [])}
                    _luns_required_set = set(_lundict.keys())
                    _missing = _luns_required_set - _luns_present_set
                    _extra = _luns_present_set - _luns_required_set
                    if _missing or _extra:
                        if _missing:
                            self.logger.debug('HA IQN %r missing LUNs %r', _iqn, _missing)
                        if _extra:
                            self.logger.debug('HA IQN %r extra LUNs %r', _iqn, _extra)
                        return False
                else:
                    self.logger.debug('HA IQN missing %r', _iqn)
                    return False

            # Now let's ensure that the devices surfaced all the way
            _devices = set()
            for devs in _logged_in_iqns.values():
                _devices.update(devs)
            _cm_devices = set(await self.middleware.call('iscsi.scst.copy_manager_devices'))
            _missing = _devices - _cm_devices
            if _missing:
                self.logger.debug('Some devices did not surface through copy manager %r', _missing)
                return False

        except Exception:
            self.logger.warning('Failed to check LUNs', exc_info=True)
            return False
        return True

    async def standby_recheck_ready_once(self):
        """One-shot wrapper used by setup(): runs standby_recheck_ready only on
        the first invocation after middlewared startup. The failover on-connect
        callback fires on every (re)connect of the heartbeat, but we only want
        to re-derive standby_alua_ready once at startup."""
        if self._recheck_ready_done:
            return
        self._recheck_ready_done = True
        await self.standby_recheck_ready()

    async def standby_recheck_ready(self):
        """Called once at middlewared startup (when system.ready is already True,
        i.e. middlewared was restarted after boot rather than starting at boot).

        If iscsitarget is already running on this STANDBY node with all ALUA state
        intact, flip standby_alua_ready so the next failover can take the LUN-replace
        fast path in become_active without restarting iscsitarget. If iscsitarget is
        running but state is inconsistent (e.g. extents added on ACTIVE while this
        middlewared was down), kick off standby_after_start to heal it.
        """
        if await self.middleware.call('iscsi.global.lio_enabled'):
            return
        if not await self.middleware.call('iscsi.global.alua_enabled'):
            return
        if await self.middleware.call('failover.status') != 'BACKUP':
            return
        if await self.call2(self.s.service.get_unit_state, 'iscsitarget') != 'active':
            return
        if await self.middleware.call('iscsi.alua.has_active_jobs'):
            return

        try:
            logged_in = await self.middleware.call('iscsi.extent.logged_in_extents')
            standby_clustered = set(await self.middleware.call('iscsi.target.clustered_extents'))
            active_clustered = set(await self.middleware.call(
                'failover.call_remote', 'iscsi.target.clustered_extents',
            ))
        except Exception:
            self.logger.warning('standby_recheck_ready: failed to gather ALUA state', exc_info=True)
            return

        # logged_in_extents on STANDBY is the bridge between the two clustered_extents
        # views: keys are extent names (matching ACTIVE's view of SCST handlers),
        # values are STANDBY-side host devs (matching STANDBY's view).
        if (set(logged_in.values()) == standby_clustered
                and set(logged_in.keys()) == active_clustered):
            self.enabled = set(logged_in.keys())
            self._standby_write_empty_config = False
            self.standby_alua_ready = True
            self.logger.debug('ALUA already configured on STANDBY; marked ready')
        else:
            self.logger.debug('ALUA state inconsistent on STANDBY restart; running standby_after_start')
            await self.middleware.call('iscsi.alua.standby_after_start')

    @job(lock='standby_after_start', transient=True, lock_queue_size=1)
    async def standby_after_start(self, job):
        # This job may have been queued while we were BACKUP, but only start running
        # after a failover made us MASTER.  If so, there is nothing to do.
        if await self.middleware.call('failover.status') != 'BACKUP':
            job.set_progress(100, 'Not STANDBY, skipping')
            self.logger.debug('ALUA standby start skipped: not BACKUP')
            return
        job.set_progress(0, 'ALUA starting on STANDBY')
        self.logger.debug('ALUA starting on STANDBY')
        self.standby_starting = True
        self.standby_alua_ready = False
        self.enabled = set()

        local_requires_reload = False
        remote_requires_reload = False

        # We are the STANDBY node.  Tell the ACTIVE it can logout any HA targets it had left over.
        prefix = await self.middleware.call('iscsi.target.ha_iqn_prefix')
        while self.standby_starting:
            try:
                iqns = (await self.middleware.call('failover.call_remote', 'iscsi.target.logged_in_iqns')).keys()
                ha_iqns = list(filter(lambda iqn: iqn.startswith(prefix), iqns))
                if not ha_iqns:
                    break
                await self.middleware.call('failover.call_remote', 'iscsi.target.logout_ha_targets')
                # If we have logged out targets on the ACTIVE node, then we will want to regenerate
                # the scst.conf (to remove any left-over dev_disk)
                remote_requires_reload = True
                await asyncio.sleep(1)
            except Exception:
                await asyncio.sleep(RETRY_SECONDS)
        if not self.standby_starting:
            job.set_progress(20, 'Abandoned job.')
            return
        else:
            job.set_progress(20, 'Logged out HA targets (remote node)')
            self.logger.debug('Logged out HA targets (remote node)')

        # We may want to ensure that the iSCSI service on the remote node is fully
        # up.  Since we have switched it systemd_async_start asking get_unit_state
        while self.standby_starting:
            try:
                state = await self.middleware.call('failover.call_remote', 'service.get_unit_state', ['iscsitarget'])
                if state == 'active':
                    break
                await asyncio.sleep(GET_UNIT_STATE_SECONDS)
            except Exception as e:
                # This is a fail-safe exception catch.  Should never occur.
                self.logger.warning('standby_start job: %r', e, exc_info=True)
                await asyncio.sleep(RETRY_SECONDS)
        if not self.standby_starting:
            job.set_progress(22, 'Abandoned job.')
            return
        else:
            job.set_progress(22, 'Remote iscsitarget is active')
            self.logger.debug('Remote iscsitarget is active')

        # Wait for the ACTIVE node to complete any ALUA related jobs (e.g. reset_active)
        while self.standby_starting:
            try:
                state = await self.middleware.call('failover.call_remote', 'iscsi.alua.has_active_jobs')
                if not state:
                    break
                await asyncio.sleep(RETRY_SECONDS)
            except Exception:
                # This is a fail-safe exception catch.  Should never occur.
                self.logger.exception('Failed to chech has_active_jobs')
                await asyncio.sleep(RETRY_SECONDS)
        if not self.standby_starting:
            job.set_progress(23, 'Abandoned job.')
            return
        else:
            job.set_progress(23, 'Remote node is not running ALUA jobs')
            self.logger.debug('Remote node is not running ALUA jobs')

        # Do cleanup of DLM on ACTIVE
        while self.standby_starting:
            try:
                await self.middleware.call('failover.call_remote', 'iscsi.alua.reset_active', [], {"job": True})
                if not self.standby_starting:
                    # Abandoned while the ACTIVE was resetting
                    break
                await self.middleware.call('dlm.recreate_comms_peer')
                break
            except Exception:
                # This is a fail-safe exception catch.  Should never occur.
                self.logger.warning('Unexpected failure while cleaning up ACTIVE dlm', exc_info=True)
                await asyncio.sleep(RETRY_SECONDS)
        if not self.standby_starting:
            job.set_progress(24, 'Abandoned job.')
            return
        else:
            job.set_progress(24, 'Reset dlm on ACTIVE node')
            self.logger.debug('Reset on ACTIVE node')

        # Reload on ACTIVE node.  This will ensure the HA targets are available
        if self.standby_starting:
            try:
                await self.middleware.call(
                    'failover.call_remote', 'service.control', ['RELOAD', 'iscsitarget', self.HA_PROPAGATE],
                    {'job': True},
                )
            except Exception:
                self.logger.warning('Failed to reload ACTIVE iscsitarget', exc_info=True)

        # Next login the HA targets.
        reload_remote_quick_retries = RELOAD_REMOTE_QUICK_RETRIES
        scst_missing_count = 0
        while self.standby_starting:
            try:
                while self.standby_starting:
                    try:
                        # Logout any targets that have no associated LUN (may have been BUSY during login)
                        await self.middleware.call('iscsi.target.logout_empty_ha_targets')
                        # Login any missing targets
                        before_iqns = await self.middleware.call('iscsi.target.logged_in_iqns')
                        await self.middleware.call('iscsi.target.login_ha_targets')
                        after_iqns = await self.middleware.call('iscsi.target.logged_in_iqns')
                        if before_iqns != after_iqns:
                            await asyncio.sleep(HA_TARGET_SETTLE_SECONDS)
                        active_iqns = await self.middleware.call('iscsi.target.active_ha_iqns')
                        after_iqns_set = set(after_iqns.keys())
                        active_iqns_set = set(active_iqns.values())
                        if active_iqns_set.issubset(after_iqns_set):
                            break
                        job.set_progress(23, f'Detected {len(active_iqns_set - after_iqns_set)} missing HA targets')
                        if reload_remote_quick_retries > 0:
                            await self.middleware.call(
                                'failover.call_remote',
                                'service.control',
                                ['RELOAD', 'iscsitarget', self.HA_PROPAGATE],
                                {'job': True},
                            )
                            reload_remote_quick_retries -= 1
                            await asyncio.sleep(HA_TARGET_SETTLE_SECONDS)
                        else:
                            await self.middleware.call(
                                'failover.call_remote',
                                'service.control',
                                ['RELOAD', 'iscsitarget', self.HA_PROPAGATE],
                                {'job': True},
                            )
                            await asyncio.sleep(REMOTE_RELOAD_LONG_DELAY_SECS)
                    except Exception:
                        if reload_remote_quick_retries > 0:
                            await self.middleware.call(
                                'failover.call_remote',
                                'service.control',
                                ['RELOAD', 'iscsitarget', self.HA_PROPAGATE],
                                {'job': True},
                            )
                            reload_remote_quick_retries -= 1
                        await asyncio.sleep(RETRY_SECONDS)
                if not self.standby_starting:
                    job.set_progress(25, 'Abandoned job.')
                    return
                else:
                    job.set_progress(25, 'Logged in HA targets')
                    self.logger.debug('Logged in HA targets')

                # Now that we've logged in the HA targets, regenerate the config so that the
                # dev_disk DEVICEs are present (we cleared _standby_write_empty_config above).
                # We will need these, so that then we can switch them to cluster_mode
                await (await self.call2(self.s.service.control, 'RELOAD', 'iscsitarget')).wait(raise_error=True)
                job.set_progress(30, 'Non cluster_mode config written')

                # Sanity check that all the targets surfaced up thru SCST okay.
                devices = list(itertools.chain.from_iterable([x for x in after_iqns.values() if x is not None]))
                if await self.middleware.call('iscsi.scst.check_cluster_mode_paths_present', devices):
                    self.logger.debug(f'cluster_mode surfaced for {devices}')
                    if await self.check_luns():
                        self.logger.debug('Required LUNs appear present')
                        break

                # Diagnostic only: retrying cannot help if the SCST kernel modules are not loaded.
                if await self.middleware.call('iscsi.scst.is_kernel_module_loaded'):
                    scst_missing_count = 0
                else:
                    if scst_missing_count % SCST_MISSING_LOG_INTERVAL == 0:
                        self.logger.warning('scst: kernel modules not loaded, cannot surface cluster_mode '
                                            '(%d consecutive checks)', scst_missing_count + 1)
                    scst_missing_count += 1

                self.logger.debug('Detected missing cluster_mode.  Retrying.')
                self._standby_write_empty_config = False
                await self.middleware.call('iscsi.target.logout_ha_targets')
                await (await self.call2(self.s.service.control, 'RELOAD', 'iscsitarget')).wait(raise_error=True)
                job.set_progress(20, 'Logged out HA targets (local node)')
            except Exception:
                self.logger.warning('Failed to login and surface HA targets', exc_info=True)

        # Now that the ground is cleared, start enabling cluster_mode on extents
        self.standby_skip_cluster_mode = False
        while self.standby_starting:
            try:
                # We'll refetch the extents each time round the loop in case more have been added
                extents = set((await self.middleware.call('iscsi.extent.logged_in_extents')).keys())

                # Choose the next batch of extents to enable.
                to_enable = set(itertools.islice(extents - self.enabled, CHUNK_SIZE))

                if to_enable:

                    # First we will ensure they are in cluster_mode on the ACTIVE
                    while self.standby_starting:
                        try:
                            remote_clustered_extents = set(await self.middleware.call(
                                'failover.call_remote', 'iscsi.target.clustered_extents',
                            ))
                            todo_remote = to_enable - remote_clustered_extents
                            if todo_remote:
                                remote_requires_reload = True
                                await self.middleware.call(
                                    'failover.call_remote', 'iscsi.scst.set_devices_cluster_mode',
                                    [list(todo_remote), 1],
                                )
                            else:
                                break
                        except Exception:
                            await asyncio.sleep(RETRY_SECONDS)

                    # Enable on STANDBY.  If we fail here, we'll still go back around the main loop.
                    ok = False
                    enable_retries = STANDBY_ENABLE_DEVICES_RETRIES
                    while not ok and enable_retries and self.standby_starting:
                        ok = await self.middleware.call('iscsi.alua.standby_enable_devices', list(to_enable))
                        if not ok:
                            await asyncio.sleep(1)
                        enable_retries -= 1
                    if not self.standby_starting:
                        break
                    if not ok:
                        # This shouldn't ever occur.
                        self.logger.error('Failed to enable cluster mode on devices: %r', to_enable)
                        progress = 30 + (70 * (len(self.enabled) / len(extents)))
                        job.set_progress(progress, 'Failed to enable cluster mode on devices.  Retrying.')
                        await asyncio.sleep(SLOW_RETRY_SECONDS)
                    else:
                        local_requires_reload = True
                        # Update progress
                        self.enabled.update(to_enable)
                        progress = 30 + (70 * (len(self.enabled) / len(extents)))
                        job.set_progress(progress, f'Enabled {len(self.enabled)} extents')
                        self.logger.info('Set cluster_mode on for %r extents', len(self.enabled))
                else:
                    break
            except Exception:
                # This is a fail-safe exception catch.  Should never occur.
                self.logger.warning('standby_start job', exc_info=True)
                await asyncio.sleep(RETRY_SECONDS)

        if not self.standby_starting:
            job.set_progress(100, 'Abandoned job.')
            return

        # No point trying to write a full config until we have HA targets
        self._standby_write_empty_config = False
        self.logger.debug('Clustered extents: %r', await self.middleware.call('iscsi.target.clustered_extents'))

        if remote_requires_reload:
            try:
                await self.middleware.call(
                    'failover.call_remote',
                    'service.control',
                    ['RELOAD', 'iscsitarget', self.HA_PROPAGATE],
                    {'job': True},
                )
                self.logger.debug('Reloaded iscsitarget service (remote)')
            except Exception as e:
                self.logger.warning('Failed to reload iscsitarget: %r', e, exc_info=True)
        if local_requires_reload:
            if not await self._standby_reload_local(job):
                job.set_progress(100, 'Abandoned job.')
                return
            self.logger.debug('Reloaded iscsitarget service (local)')

        job.set_progress(100, 'All targets in cluster_mode')
        self.standby_starting = False
        self.standby_alua_ready = True
        self.logger.debug('ALUA started on STANDBY')

    async def _standby_reload_local(self, job):
        """
        Reload the local iscsitarget service, retrying until the SCST configuration applies.

        A failed apply leaves SCST running with a partial configuration, e.g. FC NPIV targets (and everything
        after them) missing because the parent port has not yet logged into the fabric.  Like the other phases
        of standby_after_start this retries for as long as the job is active, so that the node is not marked
        ALUA ready (which lets become_active skip restarting iscsitarget) while partially configured.

        Stopping or restarting iscsitarget through middleware ends the retries, as before_stop clears
        standby_starting.

        Returns True once a reload succeeds, or False if the job was abandoned.
        """
        failures = 0
        while self.standby_starting:
            try:
                rjob = await self.call2(
                    self.s.service.control,
                    'RELOAD',
                    'iscsitarget',
                    validate(ServiceOptions, self.HA_PROPAGATE)
                )
                reloaded = await rjob.wait(raise_error=True)
            except Exception:
                # Fail-safe: service.control logs and returns False for reload errors.
                self.logger.warning('iscsitarget: unexpected error reloading on STANDBY', exc_info=True)
                reloaded = False

            if reloaded:
                if failures:
                    self.logger.info('iscsitarget: applied configuration on STANDBY after %d failed attempts', failures)
                return True

            failures += 1
            if failures <= len(STANDBY_RELOAD_RETRY_DELAYS):
                delay = STANDBY_RELOAD_RETRY_DELAYS[failures - 1]
            else:
                delay = STANDBY_RELOAD_SLOW_RETRY_SECONDS
            if failures == 1:
                self.logger.warning(
                    'iscsitarget: failed to apply configuration on STANDBY, some paths through this controller '
                    'may be unavailable.  Retrying until it applies'
                )
            job.set_progress(None, f'Failed to apply configuration (attempt {failures}), retrying in {delay} seconds')
            await asyncio.sleep(delay)
        return False

    @job(lock='standby_delayed_reload', transient=True)
    async def standby_delayed_reload(self, job):
        await asyncio.sleep(30)
        # Verify again that we are ALUA STANDBY
        if await self.middleware.call('iscsi.global.alua_enabled'):
            if await self.middleware.call('failover.status') == 'BACKUP':
                await (
                    await self.call2(
                        self.s.service.control, 'RELOAD', 'iscsitarget', ServiceOptions(ha_propagate=False)
                    )
                ).wait(raise_error=True)

    @job(lock='standby_fix_cluster_mode', transient=True)
    async def standby_fix_cluster_mode(self, job, devices):
        if self.standby_skip_cluster_mode or self._standby_write_empty_config is not False:
            self.logger.debug('Skipping standby_fix_cluster_mode')
            return
        job.set_progress(0, 'Fixing cluster_mode')
        logged_in_extents = await self.middleware.call('iscsi.extent.logged_in_extents')
        device_to_srcextent = {v: k for k, v in logged_in_extents.items()}
        pruned_devices = [device for device in devices if device in device_to_srcextent]
        need_to_reload = False
        for chunk in itertools.batched(pruned_devices, 10):
            # First wait to ensure cluster_mode paths are present (10 x 0.2 = 2 secs)
            retries = 10
            while retries:
                present = await self.middleware.call('iscsi.scst.check_cluster_mode_paths_present', chunk)
                if present:
                    break
                await asyncio.sleep(0.2)
                retries -= 1
            if not retries:
                self.logger.warning(f'Timed out waiting for cluster_mode to surface for some of {chunk}')
            # Next ensure cluster_mode is enabled on the ACTIVE node
            try:
                rextents = [device_to_srcextent[device] for device in chunk]
                lextents = chunk
            except KeyError:
                # Things may have been logged out since we requested last checked
                logged_in_extents = await self.middleware.call('iscsi.extent.logged_in_extents')
                device_to_srcextent = {v: k for k, v in logged_in_extents.items()}
                rextents = []
                lextents = []
                for device in chunk:
                    if device in device_to_srcextent:
                        rextents.append(device_to_srcextent[device])
                        lextents.append(device)

            if rextents:
                self.logger.debug(f'Setting cluster_mode on ACTIVE node for {rextents}')
                await self.middleware.call('failover.call_remote', 'iscsi.scst.set_devices_cluster_mode', [rextents, 1])

                # Then ensure cluster_mode is enabled on the STANDBY node.  Retry if necessary.
                retries = 10
                while retries:
                    try:
                        self.logger.debug(f'Setting cluster_mode on STANDBY node for {lextents}')
                        await self.middleware.call('iscsi.scst.set_devices_cluster_mode', lextents, 1)
                        break
                    except Exception:
                        self.logger.warning(f'Failed to set cluster_mode on STANDBY node for {lextents}', exc_info=True)
                    retries -= 1
                    await asyncio.sleep(1)
                need_to_reload = True
        if need_to_reload:
            job.set_progress(90, 'Fixed cluster_mode')
            await asyncio.sleep(1)
            self.logger.debug('Clustered extents: %r', await self.middleware.call('iscsi.target.clustered_extents'))
            # Now that we have enabled cluster_mode, need to reload iscsitarget so that
            # it will now offer the targets to the world.
            rjob = await self.call2(
                self.s.service.control,
                'RELOAD',
                'iscsitarget',
                validate(ServiceOptions, self.HA_PROPAGATE)
            )
            await rjob.wait(raise_error=True)
            job.set_progress(100, 'Reloaded iscsitarget service')
            self.logger.debug(f'Fixed cluster_mode for {len(devices)} extents (reloaded)')
        else:
            job.set_progress(100, 'Fixed cluster_mode')
            self.logger.debug(f'Fixed cluster_mode for {len(devices)} extents')

    async def wait_cluster_mode(self, target_id, extent_id):
        """After we add a target/extent mapping we wish to wait for the ALUA state to settle."""
        self.logger.debug(f'Wait for extent with ID {extent_id}')
        retries = 30
        while retries:
            # Do some basic checks each time round the loop to ensure we're still valid.
            if not await self.middleware.call("iscsi.global.alua_enabled"):
                return
            if not await self.middleware.call('failover.remote_connected'):
                return
            if await self.call2(self.s.service.get_unit_state, 'iscsitarget') not in ['active', 'activating']:
                return

            # We can only deal with active targets.  Otherwise we cannot login to the HA target from the STANDBY node.
            targetname = (await self.middleware.call(
                'iscsi.target.query', [['id', '=', target_id]], {'select': ['name']}
            ))[0]['name']
            active_targets = await self.middleware.call('iscsi.target.active_targets')
            if targetname not in active_targets:
                self.logger.debug(f'Target {targetname} is not active (in an ALUA sense)')
                return

            retries -= 1

            # The locked and enabled are already handled by active_targets check
            lextent = (await self.middleware.call(
                'iscsi.extent.query', [['id', '=', extent_id]], {'select': ['name']}
            ))[0]['name']

            # Check to see if the extent is available on the remote node yet
            logged_in_extents = await self.middleware.call('failover.call_remote', 'iscsi.extent.logged_in_extents')
            if lextent not in logged_in_extents:
                self.logger.debug(f'Sleep while we wait for {lextent} to get logged in')
                await asyncio.sleep(1)
                continue

            rextent = logged_in_extents[lextent]

            # Have the dev_handlers surfaced cluster_mode yet:
            # - local
            if not await self.middleware.call('iscsi.scst.check_cluster_mode_paths_present', [lextent]):
                self.logger.debug(f'Sleep while we wait for {lextent} cluster_mode to surface')
                await asyncio.sleep(1)
                continue
            # - remote
            if not await self.middleware.call(
                'failover.call_remote', 'iscsi.scst.check_cluster_mode_paths_present', [[rextent]]
            ):
                self.logger.debug(f'Sleep while we wait for {rextent} cluster_mode to surface')
                await asyncio.sleep(1)
                continue

            # OK, now check whether we've made it into cluster mode yet
            # - local
            if await self.middleware.call('iscsi.scst.get_cluster_mode', lextent) != "1":
                self.logger.debug(f'Sleep while we wait for {lextent} to enter cluster_mode')
                await asyncio.sleep(1)
                continue
            # - remote
            if await self.middleware.call(
                'failover.call_remote', 'iscsi.scst.get_cluster_mode', [rextent]
            ) != "1":
                self.logger.debug(f'Sleep while we wait for {rextent} to enter cluster_mode')
                await asyncio.sleep(1)
                continue

            # If we get here, we're good to go!
            self.logger.debug(f'Completed wait for {lextent}/{rextent} to enter cluster_mode')
            return

    async def removed_target_extent(self, target_name, lun, extent_name, do_reload=True):
        """This is called on the STANDBY node to remove an extent from a target."""
        if (
            await self.middleware.call("iscsi.global.alua_enabled")
            and await self.middleware.call("failover.status") == 'BACKUP'
        ):
            try:
                # First we will remove the LUN from the target.  We need to determine whether it
                # is ISCSI, FC, or BOTH
                global_basename = (await self.middleware.call('iscsi.global.config'))['basename']
                try:
                    filters = [['name', '=', target_name]]
                    options = {'select': ['mode', 'id'], 'get': True}
                    attrs = await self.middleware.call('iscsi.target.query', filters, options)

                    # iSCSI
                    if attrs['mode'] in ['ISCSI', 'BOTH']:
                        iqn = f'{global_basename}:{target_name}'
                        try:
                            await self.middleware.call('iscsi.scst.delete_iscsi_lun', iqn, lun)
                            self.logger.debug('Deleted iSCSI LUN %r for target: %r', lun, target_name)
                        except Exception:
                            self.logger.warning('Failed to delete iSCSI LUN %r for target: %r', lun, target_name)

                    # Fibre Channel
                    if attrs['mode'] in ['FC', 'BOTH']:
                        filters = [['target.id', '=', attrs['id']]]
                        options = {'select': ['wwpn', 'wwpn_b']}
                        this_node = await self.middleware.call('failover.node')
                        key = {'A': 'wwpn', 'B': 'wwpn_b'}.get(this_node)
                        for fcport in await self.middleware.call('fcport.query', filters, options):
                            if key and (wwpn := wwn_as_colon_hex(fcport.get(key))):
                                try:
                                    await self.middleware.call('iscsi.scst.delete_fc_lun', wwpn, lun)
                                    self.logger.debug('Deleted Fibre Channel LUN %r on port %r for target: %r',
                                                      lun, wwpn, target_name)
                                except Exception:
                                    self.logger.warning('Failed to delete Fibre Channel LUN %r on port %r '
                                                        'for target: %r', lun, wwpn, target_name, exc_info=True)
                except MatchNotFound:
                    self.logger.warning('Could not retrieve mode for target: %r', target_name)

                # Next we will disable cluster_mode for the extent
                ha_iqn = f'{global_basename}:HA:{target_name}'
                device = await self.middleware.call('iscsi.extent.logged_in_extent', ha_iqn, lun)
                deleted = False
                if device:
                    await self.middleware.call('iscsi.scst.set_devices_cluster_mode', [device], 0)
                    try:
                        # If this was *not* the last LUN associated with the iqn then we can
                        # attempt to optimize.
                        devices = (await self.middleware.call('iscsi.target.logged_in_iqns')).get(ha_iqn, [])
                        if len(devices) > 1:
                            await asyncio.sleep(2)
                            if deleted := await self.middleware.run_in_thread(delete_scsi_disk, device):
                                self.logger.debug('Optimized removal of %r', device)
                    except Exception:
                        self.logger.warning(
                            'Exception when attempting to optimize %r %r',
                            ha_iqn, lun, exc_info=True
                        )

                if not deleted:
                    # We have removed a LUN from a target, and failed to optimize.
                    # Therefore logout the ENTIRE target.  The subsequent reload will
                    # log back in again.
                    await self.middleware.call('iscsi.target.logout_ha_target', target_name)
            finally:
                if do_reload:
                    rjob = await self.call2(
                        self.s.service.control,
                        'RELOAD',
                        'iscsitarget',
                        validate(ServiceOptions, self.HA_PROPAGATE)
                    )
                    await rjob.wait(raise_error=True)

    async def added_target_extent(self, target_name):
        """This is called on the STANDBY node after an extent has been added to a target."""
        if (
            await self.middleware.call("iscsi.global.alua_enabled")
            and await self.middleware.call("failover.status") == 'BACKUP'
        ):
            global_basename = (await self.middleware.call('iscsi.global.config'))['basename']
            iqn = f'{global_basename}:HA:{target_name}'
            try:
                await self.middleware.call("iscsi.target.rescan_iqn", iqn)
            except Exception:
                self.logger.debug('Failed to rescan %r', iqn)

    async def has_active_jobs(self):
        """Return whether any ALUA jobs are running or queued."""
        running_jobs = await self.middleware.call(
            'core.get_jobs', [
                ('method', 'in', [
                    'iscsi.alua.reset_active',
                    'iscsi.alua.activate_extents',
                    'iscsi.alua.standby_after_start',
                    'iscsi.alua.standby_delayed_reload',
                    'iscsi.alua.standby_fix_cluster_mode',
                ]),
                ('state', 'in', ['RUNNING', 'WAITING']),
            ]
        )
        if bool(running_jobs):
            return True

        # Any RELOAD going on?
        running_jobs = await self.middleware.call(
            'core.get_jobs', [
                ('method', '=', 'service.control'),
                ('arguments', '=', ['RELOAD', 'iscsitarget']),
                ('state', 'in', ['RUNNING', 'WAITING'])
            ]
        )
        return bool(running_jobs)

    async def settled(self):
        """Check whether the ALUA state is settled"""
        if not await self.middleware.call("iscsi.global.alua_enabled"):
            return True

        # Check local: running & no active ALUA jobs
        if (await self.call2(self.s.service.get_unit_state, 'iscsitarget')) != 'active':
            return False
        if await self.middleware.call('iscsi.alua.has_active_jobs'):
            return False

        # Check remote: running & no active ALUA jobs
        try:
            if (await self.middleware.call(
                'failover.call_remote', 'service.get_unit_state', ['iscsitarget']
            )) != 'active':
                return False
            if await self.middleware.call('failover.call_remote', 'iscsi.alua.has_active_jobs'):
                return False
        except Exception:
            # If we fail to communicate with the other node, then we cannot be said to be settled.
            return False
        return True

    async def should_operate_on_standby(self):
        """Return True iff an ALUA config change made on this (ACTIVE) node also requires
        coordinating work on the STANDBY.

        Requires that ALUA is enabled, the local iscsitarget service is actually running
        (otherwise the local-side change was a no-op), and the peer is reachable.
        """
        if not await self.middleware.call('iscsi.global.alua_enabled'):
            return False
        if not await self.call2(self.s.service.started, 'iscsitarget'):
            return False
        return await self.middleware.call('failover.remote_connected')

    async def wait_for_alua_settled(self, sleep_interval=1, retries=10):
        while retries > 0:
            if await self.middleware.call('iscsi.alua.settled'):
                return
            # self.logger.debug('Waiting for ALUA settle')
            await asyncio.sleep(sleep_interval)
            retries -= 1
        self.logger.warning('Gave up waiting for ALUA to settle')

    @job(lock='force_close_sessions', transient=True, lock_queue_size=1)
    async def force_close_sessions(self, job):
        job.set_progress(0, 'Start force-close of iSCSI sessions')
        self.logger.debug('Start force-close of iSCSI sessions')

        await run('scst_util.sh', 'force-close')

        job.set_progress(100, 'Complete force-close of iSCSI sessions')
        self.logger.debug('Complete force-close of iSCSI sessions')

    @job(lock='reset_active', lock_queue_size=1)
    async def reset_active(self, job):
        """Job to be run on the ACTIVE node before the STANDBY node will join."""
        self.standby_starting = False
        try:
            dlm_ra = await self.middleware.call('dlm.reset_active')
            await job.wrap(dlm_ra)
        finally:
            # Release any LUN-replace cleanup that was parked by
            # enable_async_lun_replace. dlm.reset_active does eject_peer
            # before any of its other steps, so by the time we get here the
            # peer is already out of the DLM lockspaces -- which is the only
            # prerequisite the parked work has.
            await self.middleware.call('iscsi.scst.disable_async_lun_replace')

        # Log out any leftover HA iSCSI sessions to the (former) peer. The
        # failover event's handle_alua block defers this logout to reset_active
        # so the ALUA tgt_dev filter stays in place across the LUN replace.
        # It also keeps dlm.remote_down's logged_in_extents guard from tripping
        # later: without this, lingering sessions die only when their NOP-out
        # timer expires, which can keep remote_down skipping reset_active for
        # minutes. Swallow failures -- the NOP-out timeout is the backstop.
        try:
            remote_ip = await self.middleware.call('failover.remote_ip')
            if remote_ip:
                await self.middleware.call('iscsi.target.logout_all', remote_ip)
        except Exception:
            self.logger.warning('reset_active: logout_all failed', exc_info=True)


def _on_remote_connect(middleware, *args, **kwargs):
    # Fires from the ha_connection thread when the failover heartbeat
    # (re)connects to the peer. The _once wrapper makes this a no-op on every
    # connect after the first, so a transient reconnect won't re-trigger work.
    middleware.call_sync('iscsi.alua.standby_recheck_ready_once')


async def setup(middleware):
    # Only relevant when middlewared was restarted after boot (iscsitarget may
    # already be running). At boot, system.ready is not yet True and the normal
    # iscsitarget after_start hook handles ALUA bring-up.
    if not await middleware.call('system.ready'):
        return
    # The recheck makes a failover.call_remote, so we have to wait until the
    # failover remote client has actually connected to the peer. Register an
    # on-connect callback to cover the "not yet connected" case, then fire
    # immediately if the connection is already up.
    await middleware.call('failover.remote_on_connect', _on_remote_connect)
    if await middleware.call('failover.remote_connected'):
        await middleware.call('iscsi.alua.standby_recheck_ready_once')
