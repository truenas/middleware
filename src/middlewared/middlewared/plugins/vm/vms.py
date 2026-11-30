import errno
import functools
import os
import re
import shlex
import shutil
import uuid

from truenas_pylibvirt import DomainDoesNotExistError
from truenas_pylibvirt.domain.base.configuration import parse_numeric_set

import middlewared.sqlalchemy as sa
from middlewared.api import api_method
from middlewared.api.current import (
    VMEntry, VMCreateArgs, VMCreateResult, VMUpdateArgs, VMUpdateResult, VMDeleteArgs, VMDeleteResult,
    VMBootloaderOvmfChoicesArgs, VMBootloaderOvmfChoicesResult, VMBootloaderOptionsArgs, VMBootloaderOptionsResult,
    VMStatusArgs, VMStatusResult, VMLogFilePathArgs, VMLogFilePathResult, VMLogFileDownloadArgs,
    VMLogFileDownloadResult,
)
from middlewared.plugins.zfs_.utils import zvol_path_to_name
from middlewared.pylibvirt import gather_pylibvirt_domains_states, get_pylibvirt_domain_state
from middlewared.service import CallError, CRUDService, job, private, ValidationErrors
from middlewared.utils.libvirt.utils import ACTIVE_STATES, same_uuid

from .utils import delete_vm_state, rename_vm_state, vm_state_missing_sources


BOOT_LOADER_OPTIONS = {
    'UEFI': 'UEFI',
    'UEFI_CSM': 'Legacy BIOS',
}
RE_NAME = re.compile(r'^[a-zA-Z_0-9]+$')


class VMModel(sa.Model):
    __tablename__ = 'vm_vm'

    id = sa.Column(sa.Integer(), primary_key=True)
    name = sa.Column(sa.String(150))
    description = sa.Column(sa.String(250))
    vcpus = sa.Column(sa.Integer(), default=1)
    memory = sa.Column(sa.Integer())
    min_memory = sa.Column(sa.Integer(), nullable=True)
    autostart = sa.Column(sa.Boolean(), default=False)
    time = sa.Column(sa.String(5), default='LOCAL')
    bootloader = sa.Column(sa.String(50), default='UEFI')
    cores = sa.Column(sa.Integer(), default=1)
    threads = sa.Column(sa.Integer(), default=1)
    hyperv_enlightenments = sa.Column(sa.Boolean(), default=False)
    shutdown_timeout = sa.Column(sa.Integer(), default=90)
    cpu_mode = sa.Column(sa.Text())
    cpu_model = sa.Column(sa.Text(), nullable=True)
    cpuset = sa.Column(sa.Text(), default=None, nullable=True)
    nodeset = sa.Column(sa.Text(), default=None, nullable=True)
    pin_vcpus = sa.Column(sa.Boolean(), default=False)
    hide_from_msr = sa.Column(sa.Boolean(), default=False)
    suspend_on_snapshot = sa.Column(sa.Boolean(), default=True)
    ensure_display_device = sa.Column(sa.Boolean(), default=True)
    arch_type = sa.Column(sa.String(255), default=None, nullable=True)
    video_model = sa.Column(sa.String(50))
    machine_type = sa.Column(sa.String(255), default=None, nullable=True)
    uuid = sa.Column(sa.String(255))
    command_line_args = sa.Column(sa.Text(), default='', nullable=False)
    bootloader_ovmf = sa.Column(sa.String(1024), default='OVMF_CODE.fd')
    trusted_platform_module = sa.Column(sa.Boolean(), default=False)
    enable_cpu_topology_extension = sa.Column(sa.Boolean(), default=False)
    enable_secure_boot = sa.Column(sa.Boolean(), default=False, nullable=False)


@functools.cache
def ovmf_options():
    with os.scandir('/usr/share/OVMF') as entries:
        return [entry.name for entry in entries if re.findall(r'^OVMF_CODE.*.fd', entry.name)]


class VMService(CRUDService):

    class Config:
        namespace = 'vm'
        datastore = 'vm.vm'
        datastore_extend = 'vm.extend'
        datastore_extend_context = 'vm.extend_context'
        cli_namespace = 'service.vm'
        role_prefix = 'VM'
        entry = VMEntry

    @api_method(VMBootloaderOvmfChoicesArgs, VMBootloaderOvmfChoicesResult, roles=['VM_READ'])
    def bootloader_ovmf_choices(self):
        """
        Retrieve bootloader ovmf choices
        """
        return {path: path for path in ovmf_options()}

    @private
    def extend_context(self, rows, extra):
        return {
            'states': gather_pylibvirt_domains_states(
                self.middleware,
                rows,
                self.middleware.libvirt_domains_manager.vms_connection,
                lambda vm: self.middleware.call_sync(
                    'vm.pylibvirt_vm', self.extend_vm(vm),
                ),
            ),
        }

    @private
    def extend(self, vm, context):
        vm['status'] = get_pylibvirt_domain_state(context['states'], vm)
        self.extend_vm(vm)
        return vm

    @private
    def extend_vm(self, vm):
        vm['devices'] = self.middleware.call_sync(
            'vm.device.query',
            [('vm', '=', vm['id'])],
            {'force_sql_filters': True},
        )
        vm['display_available'] = any(device['attributes']['dtype'] == 'DISPLAY' for device in vm['devices'])
        return vm

    @api_method(VMBootloaderOptionsArgs, VMBootloaderOptionsResult, roles=['VM_READ'])
    async def bootloader_options(self):
        """
        Supported motherboard firmware options.
        """
        return BOOT_LOADER_OPTIONS

    @api_method(
        VMCreateArgs,
        VMCreateResult,
        audit='VM create',
        audit_extended=lambda data: data['name'],
    )
    async def do_create(self, data):
        """
        Create a Virtual Machine (VM).

        Maximum of 16 guest virtual CPUs are allowed. By default, every virtual CPU is configured as a
        separate package. Multiple cores can be configured per CPU by specifying `cores` attributes.
        `vcpus` specifies total number of CPU sockets. `cores` specifies number of cores per socket. `threads`
        specifies number of threads per core.

        `ensure_display_device` when set ( the default ) will ensure that the guest always has access to a video device.
        For headless installations like ubuntu server this is required for the guest to operate properly. However
        for cases where consumer would like to use GPU passthrough and does not want a display device added should set
        this to `false`.

        `arch_type` refers to architecture type and can be specified for the guest. By default the value is `null` and
        system in this case will choose a reasonable default based on host.

        `machine_type` refers to machine type of the guest based on the architecture type selected with `arch_type`.
        By default the value is `null` and system in this case will choose a reasonable default based on `arch_type`
        configuration.

        `shutdown_timeout` indicates the time in seconds the system waits for the VM to cleanly shutdown. During system
        shutdown, if the VM hasn't exited after a hardware shutdown signal has been sent by the system within
        `shutdown_timeout` seconds, system initiates poweroff for the VM to stop it.

        `hide_from_msr` is a boolean which when set will hide the KVM hypervisor from standard MSR based discovery and
        is useful to enable when doing GPU passthrough.

        `hyperv_enlightenments` can be used to enable subset of predefined Hyper-V enlightenments for Windows guests.
        These enlightenments improve performance and enable otherwise missing features.

        `suspend_on_snapshot` is a boolean attribute which when enabled will automatically pause/suspend VMs when
        a snapshot is being taken for periodic snapshot tasks. For manual snapshots, if user has specified vms to
        be paused, they will be in that case.
        """
        if data.get('video_model') is None:
            data['video_model'] = 'VGA'

        verrors = ValidationErrors()
        await self.common_validation(verrors, 'vm_create', data)

        if data['bootloader_ovmf'] and data['bootloader_ovmf'] not in await self.middleware.call(
            'vm.bootloader_ovmf_choices'
        ):
            verrors.add(
                'vm_create.bootloader_ovmf',
                'Invalid bootloader ovmf choice specified'
            )

        if data['enable_secure_boot']:
            # Only q35 machine type supports secure boot
            # https://docs.openstack.org/nova/latest/admin/secure-boot.html
            if not data['machine_type']:
                data['machine_type'] = 'pc-q35-6.2'
                if not data['arch_type']:
                    # If arch type is not specified, we assume x86_64 architecture
                    # we set this because otherwise vm.update will fail if this is not set
                    # explicitly
                    data['arch_type'] = 'x86_64'
            elif data['machine_type'] and 'pc-q35' not in data['machine_type']:
                verrors.add(
                    'vm_create.machine_type',
                    'Secure boot is only available in q35 machine type'
                )

            if data['bootloader_ovmf'] is None:
                data['bootloader_ovmf'] = 'OVMF_CODE_4M.secboot.fd'

            if 'secboot' not in data['bootloader_ovmf'].lower():
                verrors.add(
                    'vm_create.bootloader_ovmf',
                    'Select a bootloader_ovmf that supports secure boot i.e OVMF_CODE_4M.secboot.fd'
                )

        if data['bootloader_ovmf'] is None:
            data['bootloader_ovmf'] = 'OVMF_CODE_4M.fd'

        verrors.check()

        vm_id = await self.middleware.call('datastore.insert', 'vm.vm', data)
        await self.middleware.call('etc.generate', 'libvirt_guests')

        return await self.get_instance(vm_id)

    @private
    async def common_validation(self, verrors, schema_name, data, old=None):
        if not data.get('uuid'):
            data['uuid'] = str(uuid.uuid4())

        if old is None or data['uuid'] != old['uuid']:
            rows = await self.middleware.call('datastore.query', 'vm.vm', [])
            if any(
                (old is None or row['id'] != old['id']) and row['uuid'] and same_uuid(data['uuid'], row['uuid'])
                for row in rows
            ):
                verrors.add(f'{schema_name}.uuid', 'A VM with this UUID already exists.', errno.EEXIST)

        if not await self.middleware.call('vm.license_active'):
            verrors.add(
                f'{schema_name}.name',
                'System is not licensed to use VMs'
            )

        if data['min_memory'] and data['min_memory'] > data['memory']:
            verrors.add(
                f'{schema_name}.min_memory',
                'Minimum memory should not be greater than defined/maximum memory'
            )

        try:
            shlex.split(data['command_line_args'])
        except ValueError as e:
            verrors.add(
                f'{schema_name}.command_line_args',
                f'Parse error: {e.args[0]}'
            )

        vcpus = data['vcpus'] * data['cores'] * data['threads']
        if vcpus:
            flags = await self.middleware.call('vm.flags')
            max_vcpus = await self.middleware.call('vm.maximum_supported_vcpus')
            if vcpus > max_vcpus:
                verrors.add(
                    f'{schema_name}.vcpus',
                    f'Maximum {max_vcpus} vcpus are supported.'
                    f'Please ensure the product of "{schema_name}.vcpus", "{schema_name}.cores" and '
                    f'"{schema_name}.threads" is less than {max_vcpus}.'
                )
            elif flags['intel_vmx']:
                if vcpus > 1 and flags['unrestricted_guest'] is False:
                    verrors.add(
                        f'{schema_name}.vcpus', 'Only one Virtual CPU is allowed in this system.')
            elif flags['amd_rvi']:
                if vcpus > 1 and flags['amd_asids'] is False:
                    verrors.add(
                        f'{schema_name}.vcpus', 'Only one virtual CPU is allowed in this system.'
                    )
            elif not await self.middleware.call('vm.supports_virtualization'):
                verrors.add(
                    schema_name, 'This system does not support virtualization.'
                )

        if data.get('arch_type') or data.get('machine_type'):
            choices = await self.middleware.call('vm.guest_architecture_and_machine_choices')
            if data.get('arch_type') and data['arch_type'] not in choices:
                verrors.add(f'{schema_name}.arch_type',
                            'Specified architecture type is not supported on this system')
            if data.get('machine_type'):
                if not data.get('arch_type'):
                    verrors.add(
                        f'{schema_name}.arch_type', f'Must be specified when "{schema_name}.machine_type" is set'
                    )
                elif data['arch_type'] in choices and data['machine_type'] not in choices[data['arch_type']]:
                    verrors.add(
                        f'{schema_name}.machine_type',
                        f'Specified machine type is not supported for {choices[data["arch_type"]]!r} architecture type'
                    )

        if data.get('cpu_mode') != 'CUSTOM' and data.get('cpu_model'):
            verrors.add(
                f'{schema_name}.cpu_model',
                'This attribute should not be specified when "cpu_mode" is not "CUSTOM".'
            )
        elif data.get('cpu_model') and data['cpu_model'] not in await self.middleware.call('vm.cpu_model_choices'):
            verrors.add(f'{schema_name}.cpu_model',
                        'Please select a valid CPU model.')

        if 'name' in data:
            filters = [('name', '=', data['name'])]
            if old:
                filters.append(('id', '!=', old['id']))
            if await self.middleware.call('vm.query', filters):
                verrors.add(
                    f'{schema_name}.name',
                    'This name already exists.', errno.EEXIST
                )
            elif not RE_NAME.search(data['name']):
                verrors.add(
                    f'{schema_name}.name',
                    'Only alphanumeric characters are allowed.'
                )

        if data['pin_vcpus']:
            if not data['cpuset']:
                verrors.add(
                    f'{schema_name}.cpuset',
                    f'Must be specified when "{schema_name}.pin_vcpus" is set.'
                )
            else:
                try:
                    cpus = parse_numeric_set(data['cpuset'])
                except ValueError as e:
                    verrors.add(f'{schema_name}.cpuset', f'Invalid cpuset format: {e}')
                else:
                    if len(cpus) != vcpus:
                        verrors.add(
                            f'{schema_name}.pin_vcpus',
                            f'Number of cpus in "{schema_name}.cpuset" must be equal to total number '
                            'vcpus if pinning is enabled.'
                        )

        # TODO: Let's please implement PCI express hierarchy as the limit on devices in KVM is quite high
        # with reports of users having thousands of disks
        # Let's validate that the VM has the correct no of slots available to accommodate currently configured devices

    @api_method(
        VMUpdateArgs,
        VMUpdateResult,
        audit='VM update',
        audit_callback=True,
    )
    async def do_update(self, audit_callback, id_, data):
        """
        Update all information of a specific VM.

        `devices` is a list of virtualized hardware to attach to the virtual machine. If `devices` is not present,
        no change is made to devices. If either the device list order or data stored by the device changes when the
        attribute is passed, these actions are taken:

        1) If there is no device in the `devices` list which was previously attached to the VM, that device is
           removed from the virtual machine.
        2) Devices are updated in the `devices` list when they contain a valid `id` attribute that corresponds to
           an existing device.
        3) Devices that do not have an `id` attribute are created and attached to `id` VM.
        """

        old = await self.get_instance(id_)
        new = old.copy()
        new.update(data)
        audit_callback(new['name'])

        if new['name'] != old['name']:
            if old['status']['state'] in ACTIVE_STATES:
                raise CallError('VM name can only be changed when VM is inactive')

        verrors = ValidationErrors()
        await self.common_validation(verrors, 'vm_update', new, old=old)
        verrors.check()

        for key in ('devices', 'status', 'display_available'):
            new.pop(key, None)

        renamed = False
        if new['name'] != old['name']:
            try:
                await self.middleware.run_in_thread(
                    rename_vm_state, old['id'], old['name'], new['id'], new['name'],
                )
            except FileExistsError as e:
                raise CallError(
                    f'Cannot rename VM {old["name"]!r} -> {new["name"]!r}: on-disk state already '
                    'exists at the destination (likely stale NVRAM/TPM left over from a '
                    'previously deleted VM). Name change aborted; VM configuration is unchanged.'
                ) from e
            except OSError as e:
                raise CallError(
                    f'Failed to rename VM state for {old["name"]!r} -> {new["name"]!r}: '
                    f'{e.strerror or e} (errno={e.errno}). Name change aborted; '
                    f'VM configuration is unchanged.'
                ) from e
            renamed = True

            missing = await self.middleware.run_in_thread(
                vm_state_missing_sources, new['id'], new['name'],
                old['bootloader'], old['trusted_platform_module'],
            )
            if missing:
                self.logger.warning(
                    '%s: rename to %r proceeded with no prior on-disk state for %s; '
                    'libvirt/swtpm will initialise fresh state on next start.',
                    old['name'], new['name'], ', '.join(missing),
                )

        try:
            await self.middleware.call('datastore.update', 'vm.vm', id_, new)
        except Exception:
            if renamed:
                try:
                    await self.middleware.run_in_thread(
                        rename_vm_state, new['id'], new['name'], old['id'], old['name'],
                    )
                except Exception:
                    self.logger.error(
                        '%s: state-file rollback failed after DB update failure',
                        old['name'], exc_info=True,
                    )
            raise

        if old['shutdown_timeout'] != new['shutdown_timeout']:
            await self.middleware.call('etc.generate', 'libvirt_guests')

        return await self.get_instance(id_)

    @api_method(
        VMDeleteArgs,
        VMDeleteResult,
        audit='VM delete',
        audit_callback=True,
    )
    def do_delete(self, audit_callback, id_, data):
        """
        Delete a VM.
        """
        vm = self.middleware.call_sync('vm.get_instance', id_)
        audit_callback(vm['name'])
        force_delete = data.get('force')

        if vm['status']['state'] in ACTIVE_STATES and not force_delete:
            raise CallError(
                f'{vm["name"]!r} is {vm["status"]["state"].lower()}; stop the VM first or pass force to delete it.',
                errno.EBUSY,
            )

        # Stop and undefine the domain before destroying any backing zvols so qemu
        # releases the block devices first; destroying a zvol under a live domain
        # risks guest corruption and fails with EBUSY.
        pylibvirt_vm = self.middleware.call_sync("vm.pylibvirt_vm", vm)
        try:
            self.middleware.libvirt_domains_manager.vms.delete(pylibvirt_vm)
        except DomainDoesNotExistError:
            pass

        if data['zvols']:
            devices = self.middleware.call_sync('vm.device.query', [
                ('vm', '=', id_), ('attributes.dtype', '=', 'DISK')
            ])

            for zvol in devices:
                if not zvol['attributes']['path'].startswith('/dev/zvol/'):
                    continue

                disk_name = zvol_path_to_name(zvol['attributes']['path'])
                try:
                    self.call_sync2(self.s.zfs.resource.destroy_impl, disk_name, recursive=True)
                except Exception:
                    if not force_delete:
                        raise
                    else:
                        self.logger.error(
                            'Failed to delete %r volume when removing %r VM', disk_name, vm['name'], exc_info=True
                        )

        # We remove vm devices first
        for device in vm['devices']:
            self.middleware.call_sync('vm.device.delete', device['id'], {'force': data['force']})

        self.middleware.call_sync('datastore.delete', 'vm.vm', id_)
        try:
            delete_vm_state(vm['id'], vm['name'])
        except Exception:
            self.logger.error(
                '%s: failed to remove on-disk VM state (nvram/tpm)', vm['name'], exc_info=True,
            )

        self.middleware.call_sync('etc.generate', 'libvirt_guests')

    @api_method(VMStatusArgs, VMStatusResult, roles=['VM_READ'])
    async def status(self, id_):
        """
        Get the status of `id` VM.

        Returns a dict:
            - state, RUNNING / STOPPED / SUSPENDED
            - pid, process id if RUNNING
        """
        return (await self.get_instance(id_))['status']

    @api_method(VMLogFilePathArgs, VMLogFilePathResult, roles=['VM_READ'])
    def log_file_path(self, vm_id):
        """
        Retrieve log file path of `id` VM.

        It will return path of the log file if it exists and `null` otherwise.
        """
        vm = self.middleware.call_sync('vm.get_instance', vm_id)
        path = f'/var/log/libvirt/qemu/{vm["id"]}_{vm["name"]}.log'
        return path if os.path.exists(path) else None

    @api_method(VMLogFileDownloadArgs, VMLogFileDownloadResult, roles=['VM_READ'])
    @job(pipes=['output'])
    def log_file_download(self, job, vm_id):
        """
        Retrieve log file contents of `id` VM.

        It will download empty file if log file does not exist.
        """
        if path := self.log_file_path(vm_id):
            with open(path, 'rb') as f:
                shutil.copyfileobj(f, job.pipes.output.w)
