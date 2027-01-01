from __future__ import annotations

import collections
import contextlib
import dataclasses
import errno
import functools
import hashlib
import json
import logging
import os
import subprocess
import typing

from truenas_pydisk.block import open_disk
from truenas_pydisk.block import wipe_quick as wipe_disk_quick
from truenas_pydisk.gpt import GptPartition, read_gpt
from truenas_pydisk.info import (
    DiskAttributes,
    Temperature,
    build_identifier,
    join_serial_lunid,
    list_disks,
    read_attributes,
    read_identity,
    read_temperature,
)
import truenas_pylibsed as sed

logger = logging.getLogger(__name__)

__all__ = ("DiskEntry", "iterate_disks")


SED_MAX_PASSWORD_LENGTH = 32
# sedutil-cli PBKDF2 parameters for legacy password compatibility
SEDUTIL_ITERATIONS = 75000
SEDUTIL_HASH_LEN = 32


def sedutil_hash_password(password: str, serial: bytes) -> bytes:
    """Hash a password the same way sedutil-cli does (PBKDF2-HMAC-SHA1)."""
    return hashlib.pbkdf2_hmac(
        "sha1", password.encode("utf-8"), serial, SEDUTIL_ITERATIONS, SEDUTIL_HASH_LEN
    )


@dataclasses.dataclass(frozen=True, kw_only=True)
class DiskEntry:
    name: str
    """The disk's name (i.e. 'sda')"""
    devpath: str
    """The disk's /dev path (i.e. '/dev/sda')"""

    @functools.cached_property
    def attributes(self) -> DiskAttributes:
        """The disk's attributes as reported by sysfs and the udev database"""
        return read_attributes(self.name)

    @property
    def lbs(self) -> int:
        """The disk's logical block size as reported by sysfs"""
        return self.attributes.logical_block_size

    @property
    def pbs(self) -> int:
        """The disk's physical block size as reported by sysfs"""
        return self.attributes.physical_block_size

    @property
    def size_sectors(self) -> int:
        """The disk's total size in 512-byte sectors, whatever its block size"""
        return self.attributes.size // 512

    @property
    def size_bytes(self) -> int:
        """The disk's total size in bytes"""
        return self.attributes.size

    @functools.cached_property
    def identity(self) -> tuple[str | None, str | None]:
        """The disk's serial and lunid from sysfs, or from the udev database for a disk sysfs has no serial for"""
        return read_identity(self.name)

    @property
    def serial(self) -> str | None:
        return self.identity[0]

    @property
    def lunid(self) -> str | None:
        return self.identity[1]

    @property
    def model(self) -> str | None:
        return self.attributes.model

    @property
    def vendor(self) -> str | None:
        return self.attributes.vendor

    @property
    def firmware_revision(self) -> str | None:
        return self.attributes.revision

    @property
    def media_type(self) -> str:
        return "HDD" if self.attributes.rotational else "SSD"

    @functools.cached_property
    def identifier(self) -> str:
        """Return, ideally, a unique identifier for the disk."""
        serial, lunid = self.identity
        return build_identifier(self.name, join_serial_lunid(serial, lunid), serial, self.__zfs_partition_uuid)

    def __zfs_partition_uuid(self) -> str | None:
        with contextlib.suppress(Exception):
            # We don't want to crash if we can't read partitions
            for part in filter(lambda p: p.type_name == "ZFS", self.partitions() or ()):
                return part.unique_guid

        return None

    @property
    def translation(self) -> str | None:
        """SATL for an ATA disk behind a SCSI translation layer, SNTL for an NVMe disk
        behind a tri-mode HBA (our own name, not a specification), or None."""
        return self.attributes.translation

    def __run_smartctl_cmd_impl(self, cmd: list[str], raise_alert: bool = True) -> str:
        if tl := self.translation:
            if tl == "SATL":
                cmd.extend(["-d", "sat"])
            elif tl == "SNTL":
                cmd.extend(["-d", "nvme"])

        cp = subprocess.run(
            cmd,
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf8",
            errors="ignore",
        )
        if (cp.returncode & 0b11) != 0:
            if raise_alert:
                raise OSError(f"{cmd!r} failed for {self.name} ({cp.returncode!r}):\n{cp.stderr}")
        return cp.stdout

    @typing.overload
    def smartctl_info(
        self, return_json: typing.Literal[True], raise_alert: bool = True, skip_standby: bool = False
    ) -> dict[str, typing.Any]: ...

    @typing.overload
    def smartctl_info(
        self, return_json: typing.Literal[False] = False, raise_alert: bool = True, skip_standby: bool = False
    ) -> str: ...

    def smartctl_info(
        self, return_json: bool = False, raise_alert: bool = True, skip_standby: bool = False
    ) -> dict[str, typing.Any] | str:
        """Return smartctl -x information.

        Args:
            return_json: If True, will return JSON serialized results.
                        If False, returns raw string output.
            raise_alert: If True, raise on smartctl failures.
            skip_standby: If True, pass ``-n standby`` so a disk in STANDBY/SLEEP is not
                        spun up. smartctl then exits with status 2 and returns JSON with
                        ``smartctl.exit_status == 2``. Callers that pass this must not
                        raise on that exit status (use ``raise_alert=False``).

        Returns:
            dict | str: Parsed JSON dict if return_json=True, raw string otherwise.
        """
        cmd = ["smartctl"]
        if skip_standby:
            cmd.extend(["-n", "standby"])
        cmd.extend(["-x", self.devpath])
        if return_json:
            cmd.extend(["-jc"])

        stdout = self.__run_smartctl_cmd_impl(cmd, raise_alert)
        if return_json:
            return json.loads(stdout)  # type: ignore[no-any-return]
        else:
            return stdout

    def smartctl_test(
        self, ttype: typing.Literal["long", "short", "offline", "conveyance"], raise_alert: bool = True
    ) -> None:
        """Run a SMART test.

        ttype: str The type of SMART test to be ran.
        """
        self.__run_smartctl_cmd_impl(["smartctl", self.devpath, "-t", ttype], raise_alert)

    def temp(self) -> Temperature:
        """Return temperature information as reported via sysfs by the drivetemp or nvme hwmon.

        NOTE: The `temp1_input` file will issue a command to the
        disk each time it's accessed from user-space. It's the
        callers responsibility to ensure this value is accessed
        at a frequency that makes sense."""
        return read_temperature(self.name)

    def partitions(self, dev_fd: int | None = None) -> tuple[GptPartition, ...] | None:
        """Return a tuple of `GptPartition` objects for any
        GPT partitions written to the disk."""
        try:
            if dev_fd is None:
                # Open the disk read-only. When a disk that was opened for writing is closed,
                # udev removes and adds again the by-partuuid links of the disk.
                with open_disk(self.devpath, os.O_RDONLY) as fd:
                    table = read_gpt(fd, self.lbs)
            else:
                table = read_gpt(dev_fd, self.lbs)
            return () if table is None else table.partitions
        except Exception as e:
            if isinstance(e, OSError) and e.errno == errno.ENOMEDIUM:
                # when we access the "identifier" attribute of the disk object
                # we try to read partitions on the devices which requires
                # opening the underlying device. Our users run TrueNAS
                # on extravagant hardware and, sometimes, the devices dont
                # respond very well to even opening them in RD_ONLY mode.
                # For example, opening an empty sd-card reader device
                # raises errno 123 (no medimum found). In this scenario
                # and any other, we should not crash here.
                pass
            else:
                logger.exception("Unexpected error reading partitions for device: %r", self.devpath)

            return None

    def wipe_quick(self, dev_fd: int | None = None) -> None:
        """Write 0's to the first and last 32MiB of the disk and to the first and
        last 8MiB of each GPT partition. This should remove all filesystem metadata
        and partition info."""
        if dev_fd is None:
            with open_disk(self.devpath) as fd:
                wipe_disk_quick(fd, self.lbs)
        else:
            wipe_disk_quick(dev_fd, self.lbs)

    @contextlib.contextmanager
    def _sed_fd(self, dev_fd: int | None, writable: bool, exclusive: bool = False) -> typing.Iterator[int]:
        """Yield an fd for SED operations.

        When ``dev_fd`` is provided it is used as-is and left open for the
        caller to manage. Otherwise ``self.devpath`` is opened and closed on
        exit.

        When ``exclusive`` is set, the device is opened with ``O_EXCL``. The
        open then fails with ``EBUSY`` if ZFS or anything else holds the disk.

        ``os.open`` may raise (most notably ``FileNotFoundError`` when the
        device node has gone away because the disk was physically pulled or the
        kernel reassigned it a new name). This is intentionally NOT swallowed
        here so each caller maps it to its own "unqueryable" return value via
        the ``try``/``except`` it already wraps this in.
        """
        if dev_fd is not None:
            yield dev_fd
            return
        flags = os.O_NONBLOCK | (os.O_RDWR if writable else os.O_RDONLY)
        if exclusive:
            flags |= os.O_EXCL
        fd = os.open(self.devpath, flags)
        try:
            yield fd
        finally:
            os.close(fd)

    def sed_device_info(self, dev_fd: int | None = None) -> dict[str, typing.Any] | None:
        """Perform TCG Level 0 Discovery. No authentication required.

        Returns:
            dict with device_type, ssc_type, locking, tper, geometry, etc.
            None if the device is missing or cannot be read.
        """
        try:
            with self._sed_fd(dev_fd, writable=False) as fd:
                return sed.get_device_info(fd)  # type: ignore[no-any-return]
        except Exception:
            return None

    def sed_password_error(self, password: str, is_global: bool) -> str | None:
        kind = "global" if is_global else "individual"
        min_length = (self.sed_device_info() or {}).get("min_pin_length", 0)
        length = len(password.encode("utf-8"))
        if length < min_length:
            return (
                f"The {kind} SED password is too short for disk {self.name!r}. "
                f"The disk needs at least {min_length} characters."
            )
        if length > SED_MAX_PASSWORD_LENGTH:
            return (
                f"The {kind} SED password is too long for disk {self.name!r}. "
                f"A SED password can have at most {SED_MAX_PASSWORD_LENGTH} characters."
            )
        return None

    def is_sed(self, dev_fd: int | None = None) -> bool | None:
        """Check if the disk supports SED (TCG Opal/Enterprise). None when the disk cannot be read."""
        info = self.sed_device_info(dev_fd)
        if info is None:
            return None
        return info["locking"]["supported"]  # type: ignore[no-any-return]

    def sed_status(self, dev_fd: int | None = None) -> tuple[str, int | None]:
        """Return the SED status string and the minimum SED password length for this disk.

        The status is one of: 'NO_SED', 'FAILED', 'UNINITIALIZED', 'LOCKED', 'UNLOCKED'.
        A missing device node (e.g. the disk was pulled) reports 'FAILED', i.e.
        temporarily unqueryable rather than a loss of SED capability.
        The minimum length is 0 when the disk has none and None when the status is 'FAILED'.
        """
        try:
            with self._sed_fd(dev_fd, writable=False) as fd:
                info = sed.get_device_info(fd)
                min_length = info.get("min_pin_length", 0)

                locking = info["locking"]
                if not locking["supported"]:
                    return "NO_SED", min_length
                if info.get("ssc_type") == "enterprise":
                    # Enterprise SSC drives may or may not report locking.enabled
                    # accurately when factory-fresh — this is manufacturer-dependent.
                    # Use the MSID authentication probe as the source of truth.
                    if sed.is_uninitialized(fd, device_info=info):
                        return "UNINITIALIZED", min_length
                elif not locking["enabled"]:
                    return "UNINITIALIZED", min_length
                if locking["locked"]:
                    return "LOCKED", min_length
                return "UNLOCKED", min_length
        except Exception:
            return "FAILED", None

    def sed_unlock(self, password: str, dev_fd: int | None = None) -> tuple[bool, str | None]:
        """Unlock a SED disk.

        Tries raw password first (new-style), then falls back to
        PBKDF2 hashing with Linux and BSD serial numbers for drives
        provisioned with sedutil-cli.

        Returns:
            (True, None) on success or if already unlocked.
            (False, error_message) on failure.
        """
        try:
            with self._sed_fd(dev_fd, writable=True) as fd:
                info = sed.get_device_info(fd)
                if not info["locking"]["locked"]:
                    return True, None

                pw_bytes = password.encode("utf-8")

                # 1) Try raw password (drives provisioned with truenas_pylibsed)
                try:
                    sed.unlock(fd, pw_bytes, device_info=info)
                    return True, None
                except TimeoutError:
                    raise
                except Exception:
                    pass

                # 2) Try PBKDF2 hash with Linux serial (sedutil-cli on Linux)
                try:
                    sed.unlock(fd, sedutil_hash_password(password, info["lnx_serial"]), device_info=info)
                    return True, None
                except TimeoutError:
                    raise
                except Exception:
                    pass

                # 3) Try PBKDF2 hash with BSD serial (sedutil-cli on FreeBSD)
                try:
                    sed.unlock(fd, sedutil_hash_password(password, info["bsd_serial"]), device_info=info)
                    return True, None
                except Exception as e:
                    return False, str(e)
        except Exception as e:
            return False, str(e)

    def sed_initial_setup(self, password: str, dev_fd: int | None = None) -> tuple[str, str | None]:
        """Provision a fresh SED disk with the given password.

        Returns (status, error). error is the reason for SETUP_FAILED, otherwise None.
        status is one of:
            'NO_SED'           - Device does not support SED
            'ACCESS_GRANTED'   - Already provisioned and password is valid
            'LOCKING_DISABLED' - Provisioned but locking range not enabled
            'SUCCESS'          - Setup completed successfully
            'SETUP_FAILED'     - Initial setup call failed
        """
        try:
            with self._sed_fd(dev_fd, writable=True) as fd:
                info = sed.get_device_info(fd)
                if not info["locking"]["supported"]:
                    return "NO_SED", None

                pw_bytes = password.encode("utf-8")

                if info.get("ssc_type") == "enterprise":
                    # Enterprise SSC drives may or may not report locking.enabled
                    # accurately when factory-fresh — this is manufacturer-dependent.
                    # Use the MSID authentication probe as the source of truth.
                    try:
                        uninitialized = sed.is_uninitialized(fd, device_info=info)
                    except Exception as e:
                        logger.exception("SED initial setup failed for %r", self.devpath)
                        return "SETUP_FAILED", str(e)
                    if not uninitialized:
                        try:
                            locking_info = sed.get_locking_info(fd, pw_bytes, device_info=info)
                            if locking_info["read_lock_enabled"] and locking_info["write_lock_enabled"]:
                                return "ACCESS_GRANTED", None
                            return "LOCKING_DISABLED", None
                        except Exception as e:
                            logger.exception("SED initial setup failed for %r", self.devpath)
                            return "SETUP_FAILED", str(e)
                elif info["locking"]["enabled"]:
                    try:
                        locking_info = sed.get_locking_info(fd, pw_bytes, device_info=info)
                        if locking_info["read_lock_enabled"] and locking_info["write_lock_enabled"]:
                            return "ACCESS_GRANTED", None
                        return "LOCKING_DISABLED", None
                    except Exception as e:
                        logger.exception("SED initial setup failed for %r", self.devpath)
                        return "SETUP_FAILED", str(e)

                try:
                    sed.initial_setup(fd, pw_bytes, device_info=info)
                    return "SUCCESS", None
                except Exception as e:
                    logger.exception("SED initial setup failed for %r", self.devpath)
                    return "SETUP_FAILED", str(e)
        except Exception:
            # FIXME: A SED whose device node is gone also lands here and is reported
            # as not being a SED disk. This happens when the disk drops off the bus.
            logger.exception("SED discovery failed for %r", self.devpath)
            return "NO_SED", None

    def sed_factory_reset(self, psid: str, dev_fd: int | None = None) -> tuple[bool, str]:
        """Factory reset a SED disk using the PSID from the drive label.

        WARNING: This permanently erases all data on the drive.

        Returns:
            (True, 'SUCCESS') on success.
            (False, error_message) on failure.
        """
        try:
            # The reset erases the whole disk, so refuse it while the disk is in use.
            with self._sed_fd(dev_fd, writable=True, exclusive=True) as fd:
                info = sed.get_device_info(fd)
                sed.factory_reset(fd, psid.encode("utf-8"), device_info=info)
                return True, "SUCCESS"
        except Exception as e:
            return False, str(e)

    def sed_change_password(
        self,
        old_password: bytes,
        new_password: bytes,
        dev_fd: int | None = None
    ) -> tuple[bool, str]:
        """Change the SED password.

        Returns:
            (True, 'SUCCESS') on success.
            (False, error_message) on failure.
        """
        try:
            with self._sed_fd(dev_fd, writable=True) as fd:
                info = sed.get_device_info(fd)
                sed.change_password(fd, old_password, new_password, device_info=info)
                return True, "SUCCESS"
        except Exception as e:
            return False, str(e)

    def sed_locking_info(self, password: str, dev_fd: int | None = None) -> dict[str, typing.Any] | None:
        """Query the global locking range (range 0) properties.

        Returns:
            dict with range_start, range_length, read_lock_enabled, etc.
            None on authentication failure or error.
        """
        try:
            with self._sed_fd(dev_fd, writable=False) as fd:
                info = sed.get_device_info(fd)
                locking_info: dict[str, typing.Any] = sed.get_locking_info(
                    fd, password.encode("utf-8"), device_info=info
                )
                return locking_info
        except Exception:
            return None


def iterate_disks() -> collections.abc.Generator[DiskEntry]:
    """Iterate over the whole disks that are not on an iSCSI session of this host."""
    for name in list_disks():
        yield DiskEntry(name=name, devpath=f"/dev/{name}")
