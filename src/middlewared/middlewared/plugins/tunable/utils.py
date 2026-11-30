from __future__ import annotations

import asyncio
import contextlib
import os
import subprocess
from typing import TYPE_CHECKING, Any

from middlewared.plugins.initramfs import write_initramfs_flags
from middlewared.service_exception import CallError
from middlewared.utils import run
from middlewared.utils.boot.models import BootUpdateInitramfsOptions

if TYPE_CHECKING:
    from middlewared.api.current import TunableEntry
    from middlewared.main import Middleware


TUNABLE_TYPES: list[str] = ['SYSCTL', 'UDEV', 'ZFS']
USERMODE_HELPER_SYSCTLS = frozenset({'kernel.core_pattern', 'kernel.hotplug', 'kernel.modprobe', 'kernel.poweroff_cmd'})
"""Sysctls whose value names a program that the kernel executes as root."""

_SYSCTLS: set[str] = set()


def line_break_restriction(type_: str, value: str) -> str | None:
    """Why `value` may not carry a line break, or `None` if it may.

    A `SYSCTL` value is written as `var=value` into `sysctl.d`, and a `ZFS` value into the `modprobe.d` file baked
    into the initramfs; a line break in either appends a directive of the caller's own. A udev rules file is
    legitimately multi-line.
    """
    if type_ != 'UDEV' and ('\n' in value or '\r' in value):
        return 'Line breaks are not allowed'

    return None


def root_exec_restriction(type_: str, var: str) -> str | None:
    """Why only a user with `FULL_ADMIN` may set the value of this tunable, or `None` if any caller may.

    A udev rule may carry `RUN+=`, and a usermode-helper sysctl names a program; either is run as root, so
    such a value hands the caller more than `SYSTEM_TUNABLE_WRITE` was meant to grant.
    """
    if type_ == 'UDEV':
        return 'A udev rule can run a command as root, so only a user with the `FULL_ADMIN` role may set one.'

    if type_ == 'SYSCTL' and var in USERMODE_HELPER_SYSCTLS:
        return (
            f'The kernel runs the program named by {var!r} as root, so only a user with the `FULL_ADMIN` role '
            'may set it.'
        )

    return None


def get_sysctls() -> set[str]:
    if not _SYSCTLS:
        result = subprocess.run(['sysctl', '-aN'], stdout=subprocess.PIPE)
        for line in result.stdout.decode().split('\n'):
            if line:
                _SYSCTLS.add(line)
    return _SYSCTLS


def get_sysctl(var: str) -> str:
    with open(f'/proc/sys/{var.replace(".", "/")}') as f:
        return f.read().strip()


def set_sysctl(middleware: Middleware, var: str, value: str, ha_propagate: bool = False) -> None:
    path = f'/proc/sys/{var.replace(".", "/")}'
    with contextlib.suppress(FileNotFoundError, PermissionError):
        with open(path, 'w') as f:
            f.write(value)

    if ha_propagate:
        middleware.call_sync('failover.call_remote', 'tunable.set_sysctl', [var, value])


def reset_sysctl(middleware: Middleware, tunable: TunableEntry, ha_propagate: bool = False) -> None:
    set_sysctl(middleware, tunable.var, tunable.orig_value, ha_propagate)


ZFS_PARAMETERS_DIR = '/sys/module/zfs/parameters'


def zfs_parameters() -> set[str]:
    with os.scandir(ZFS_PARAMETERS_DIR) as entries:
        return {entry.name for entry in entries}


def zfs_parameter_path(name: str) -> str:
    if '/' in name or name in ('', '.', '..'):
        raise ValueError(f'{name!r}: not a ZFS module parameter name')

    return os.path.join(ZFS_PARAMETERS_DIR, name)


def zfs_parameter_value(name: str) -> str:
    with open(zfs_parameter_path(name)) as f:
        return f.read().strip()


def set_zfs_parameter(middleware: Middleware, name: str, value: str, ha_propagate: bool = False) -> None:
    path = zfs_parameter_path(name)
    with contextlib.suppress(FileNotFoundError, PermissionError):
        with open(path, 'w') as f:
            f.write(value)

    if ha_propagate:
        middleware.call_sync('failover.call_remote', 'tunable.set_zfs_parameter', [name, value])


def reset_zfs_parameter(middleware: Middleware, tunable: TunableEntry, ha_propagate: bool = False) -> None:
    set_zfs_parameter(middleware, tunable.var, tunable.orig_value, ha_propagate)


async def handle_tunable_change(middleware: Middleware, tunable: dict[str, Any], ha_propagate: bool = False) -> None:
    if tunable['type'] == 'UDEV':
        await middleware.call('etc.generate', 'udev')
        await run(['udevadm', 'control', '-R'])

        if ha_propagate:
            await middleware.call(
                'failover.call_remote', 'tunable.handle_tunable_change', [tunable],
            )


async def generate_sysctl(middleware: Middleware, ha_propagate: bool = False) -> None:
    await middleware.call('etc.generate', 'sysctl')
    if ha_propagate:
        await middleware.call('failover.call_remote', 'etc.generate', ['sysctl'])


async def update_initramfs(middleware: Middleware, ha_propagate: bool = False) -> None:
    if not ha_propagate:
        changed = await asyncio.to_thread(write_initramfs_flags, middleware)
        await middleware.call2(middleware.services.boot.update_initramfs, BootUpdateInitramfsOptions(force=changed))
        return

    # Phase 1: materialize flag files on both nodes. Must finish on both
    # before phase 2 — boot.update_initramfs runs the initramfs hooks that
    # read those files.
    local_changed, remote_changed = await asyncio.gather(
        asyncio.to_thread(write_initramfs_flags, middleware),
        middleware.call('failover.call_remote', 'boot.write_initramfs_flags'),
    )

    # Phase 2: rebuild the initramfs on both nodes concurrently.
    results = await asyncio.gather(
        middleware.call2(middleware.services.boot.update_initramfs, BootUpdateInitramfsOptions(force=local_changed)),
        middleware.call(
            'failover.call_remote', 'boot.update_initramfs',
            [{'force': remote_changed}], {'timeout': 300},
        ),
        return_exceptions=True,
    )
    errors = []
    for node, result in zip(('local', 'remote'), results):
        if isinstance(result, Exception):
            errors.append(f'Failed to update initramfs on {node} node: {result}')
    if errors:
        raise CallError('\n'.join(errors))
