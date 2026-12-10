from __future__ import annotations

import base64
import contextlib
import glob
import hmac
import os
import pathlib
import re
import shlex
import subprocess
import tempfile
from typing import TYPE_CHECKING, Any

from truenas_os_pyutils.io import atomic_write, safe_open, safe_open_raw

from middlewared.api.current import RsyncTaskOptions, UserGetUserObj, UserGetUserObjData
from middlewared.service import CallError, ValidationErrors

from .utils import get_host_key_file_contents_from_ssh_credentials

if TYPE_CHECKING:
    from .crud import RsyncTaskServicePart

__all__ = ("host_key_is_known", "validate_rsync_task")


async def get_ssh_credentials_connect_kwargs(
    part: RsyncTaskServicePart, verrors: ValidationErrors, cred_id: int, schema: str
) -> dict[str, Any] | None:
    """Return None if the keychain credential with id `cred_id` cannot be retrieved."""
    try:
        ssh_credentials = await part.call2(
            part.s.keychaincredential.get_of_type,
            cred_id,
            "SSH_CREDENTIALS",
        )
    except CallError as e:
        verrors.add(f"{schema}.ssh_credentials", e.errmsg)
        return None

    cred_attrs = ssh_credentials.attributes.get_secret_value()
    ssh_keypair = await part.call2(
        part.s.keychaincredential.get_of_type,
        cred_attrs.private_key,
        "SSH_KEY_PAIR",
    )
    private_key = ssh_keypair.attributes.get_secret_value().private_key
    if private_key is None:
        verrors.add(f"{schema}.ssh_credentials", "SSH key pair has no private key")
        return None

    return {
        "host": cred_attrs.host,
        "port": cred_attrs.port,
        "username": cred_attrs.username,
        "private_key": private_key,
        "known_hosts": get_host_key_file_contents_from_ssh_credentials(cred_attrs),
    }


def get_connect_kwargs(
    verrors: ValidationErrors, data: dict[str, Any], schema: str, pw_dir: str
) -> dict[str, Any] | None:
    """Return None if there are no valid private key files in the home directory `pw_dir`."""
    remote_host, remote_port = data["remotehost"], data["remoteport"]

    if not remote_host:
        verrors.add(f"{schema}.remotehost", "This field is required")

    if not remote_port:
        verrors.add(f"{schema}.remoteport", "This field is required")

    search = os.path.join(pw_dir, ".ssh", "id_[edr]*")
    exclude_from_search = os.path.join(pw_dir, ".ssh", "id_[edr]*pub")
    key_files = set(glob.glob(search)) - set(glob.glob(exclude_from_search))

    if not key_files:
        verrors.add(
            f"{schema}.user",
            "In order to use rsync over SSH you need a user with a private key (DSA/ECDSA/RSA) set up in home dir.",
        )

    if verrors:
        return None

    for file in set(key_files):
        # file holds a private key and it's permissions should be 600
        if os.stat(file).st_mode & 0o077 != 0:
            verrors.add(
                f"{schema}.user",
                f"Permissions {str(oct(os.stat(file).st_mode & 0o777))[2:]} for {file} are too open. "
                f"Please correct them by running chmod 600 {file}",
            )
            key_files.discard(file)

    if "@" in remote_host:
        remote_username, remote_host = remote_host.rsplit("@", 1)
    else:
        remote_username = data["user"]

    return {
        "host": remote_host,
        "port": remote_port,
        "username": remote_username,
        "client_keys": key_files,
    }


KNOWN_HOSTS_MAX_SIZE = 4 * 1024 * 1024


def known_hosts_patterns(known_hosts: str) -> list[str]:
    """
    Return the host field of each host key line in `known_hosts`. Raise ValueError for a line that is not valid.
    `@cert-authority` and `@revoked` lines are checked, but they do not hold host keys.
    """
    patterns = []
    for number, line in enumerate(known_hosts.splitlines(), 1):
        fields = line.split()
        if not fields or fields[0].startswith("#"):
            continue

        marker = fields[0].startswith("@")
        if len(fields) < (4 if marker else 3):
            raise ValueError(f"Invalid entry on line {number}")

        if not marker:
            patterns.append(fields[0])

    return patterns


def host_matches(name: str, patterns: str) -> bool:
    """Match `name` against a known_hosts host field. The field is one hashed name or a list of patterns."""
    if patterns.startswith("|1|"):
        try:
            salt, digest = (base64.b64decode(value, validate=True) for value in patterns[3:].split("|"))
        except ValueError:
            return False

        return hmac.compare_digest(hmac.digest(salt, name.encode(), "sha1"), digest)

    matched = False
    for pattern in patterns.lower().split(","):
        regex = re.escape(pattern.removeprefix("!")).replace(r"\*", ".*").replace(r"\?", ".")
        if re.fullmatch(regex, name):
            if pattern.startswith("!"):
                # A negated pattern overrides all other patterns of the line
                return False

            matched = True

    return matched


def host_key_is_known(known_hosts: str, host: str, port: int) -> bool:
    """
    `known_hosts` stores a non-default port as a `[host]:port` entry, so the port is a part of the lookup.
    Like OpenSSH, also accept a plain `host` entry for a non-default port.
    Raise ValueError if `known_hosts` has a line that is not valid.
    """
    host = host.lower()
    names = [host] if port == 22 else [f"[{host}]:{port}", host]
    return any(host_matches(name, patterns) for patterns in known_hosts_patterns(known_hosts) for name in names)


def get_known_hosts(
    verrors: ValidationErrors,
    schema: str,
    known_hosts_path: pathlib.Path,
    ssh_dir_path: pathlib.Path,
    ssh_keyscan: bool,
    host: str,
    port: int,
    pw_uid: int,
    pw_gid: int,
) -> str | None:
    try:
        try:
            with safe_open(str(known_hosts_path)) as f:
                known_hosts_text: str = f.read(KNOWN_HOSTS_MAX_SIZE)
        except FileNotFoundError:
            known_hosts_text = ""

        known = host_key_is_known(known_hosts_text, host, port)
    except Exception as e:
        verrors.add(
            f"{schema}.remotehost",
            f"Failed to load {known_hosts_path}: {e}",
        )
        return None

    if not ssh_keyscan or known:
        return known_hosts_text

    if known_hosts_text and not known_hosts_text.endswith("\n"):
        known_hosts_text += "\n"

    known_hosts_text += subprocess.run(
        ["ssh-keyscan", "-p", str(port), "--", host],
        capture_output=True,
        check=True,
        encoding="utf-8",
        errors="ignore",
    ).stdout

    # If for whatever reason the dir does not exist, let's create it
    # An example of this is when we run rsync tests we nuke the directory
    try:
        with safe_open_raw(str(ssh_dir_path.parent), os.O_DIRECTORY) as home_fd:
            try:
                os.mkdir(ssh_dir_path.name, 0o700, dir_fd=home_fd)
            except FileExistsError:
                pass

            with safe_open_raw(ssh_dir_path.name, os.O_DIRECTORY, dir_fd=home_fd) as ssh_dir_fd:
                os.fchown(ssh_dir_fd, pw_uid, pw_gid)

        with atomic_write(str(known_hosts_path), "w", uid=pw_uid, gid=pw_gid, perms=0o600) as f:
            f.write(known_hosts_text)
    except OSError as e:
        verrors.add(f"{schema}.remotehost", f"Failed to update {known_hosts_path}: {e.strerror}")
        return None

    return known_hosts_text


def write_temporary_file(exit_stack: contextlib.ExitStack[bool | None], text: str) -> str:
    """Write `text` to a file that only root can read. The file is deleted when `exit_stack` closes."""
    f = exit_stack.enter_context(tempfile.NamedTemporaryFile("w"))
    f.write(text)
    f.flush()
    return f.name


def validate_remote_path(
    verrors: ValidationErrors, schema: str, connect_kwargs: dict[str, Any], remote_path: str
) -> None:
    host, port, username = connect_kwargs["host"], connect_kwargs["port"], connect_kwargs["username"]
    command = [
        "ssh",
        "-F/dev/null",
        "-oBatchMode=yes",
        "-oConnectTimeout=5",
        "-oGlobalKnownHostsFile=/dev/null",
        "-oIdentitiesOnly=yes",
        "-oLogLevel=ERROR",
        "-oStrictHostKeyChecking=yes",
        f"-p{port}",
        f"-l{username}",
    ]
    with contextlib.ExitStack() as exit_stack:
        command.append(f"-oUserKnownHostsFile={write_temporary_file(exit_stack, connect_kwargs['known_hosts'])}")
        if "private_key" in connect_kwargs:
            key_files = [write_temporary_file(exit_stack, connect_kwargs["private_key"])]
        else:
            key_files = connect_kwargs["client_keys"]

        command += [f"-i{key_file}" for key_file in key_files]
        command += ["--", host, f"ls -d {shlex.quote(remote_path)}"]
        result = subprocess.run(command, capture_output=True, encoding="utf-8", errors="ignore")

    if result.returncode == 0:
        return

    # ssh exits with 255 when it fails, otherwise with the exit code of the remote command
    stderr = result.stderr.replace("\r", "").strip()
    if result.returncode != 255:
        verrors.add(
            f"{schema}.remotepath",
            "The Remote Path you specified does not exist or is not a directory. "
            "Either create one yourself on the remote machine or uncheck the "
            f"validate_rpath field. {stderr}",
        )
    elif "Host key verification failed" in stderr:
        # The line before the last one gives the reason. The lines above it warn at length about a changed key.
        lines = stderr.splitlines()
        verrors.add(
            f"{schema}.remotehost",
            f"Failed to verify remote host key: {lines[-2] if len(lines) > 1 else lines[-1]}",
            CallError.ESSLCERTVERIFICATIONERROR,
        )
    else:
        verrors.add(
            f"{schema}.remotehost",
            f"Failed to connect to remote host {host} on port {port} as user {username}: {stderr}",
        )


async def validate_ssh_task(
    part: RsyncTaskServicePart, verrors: ValidationErrors, data: dict[str, Any], schema: str, user: UserGetUserObjData
) -> None:
    connect_kwargs = None
    if data["ssh_credentials"]:
        connect_kwargs = await get_ssh_credentials_connect_kwargs(part, verrors, data["ssh_credentials"], schema)

    # The other checks read and write files and run commands, so one thread does all of them
    await part.middleware.run_in_thread(validate_ssh_connection, verrors, data, schema, user, connect_kwargs)


def validate_ssh_connection(
    verrors: ValidationErrors,
    data: dict[str, Any],
    schema: str,
    user: UserGetUserObjData,
    connect_kwargs: dict[str, Any] | None,
) -> None:
    ssh_dir_path = pathlib.Path(os.path.join(user.pw_dir, ".ssh"))
    known_hosts_path = pathlib.Path(os.path.join(ssh_dir_path, "known_hosts"))

    known_hosts_location: Any
    if data["ssh_credentials"]:
        known_hosts_location = "SSH Connection Settings"
    else:
        connect_kwargs = get_connect_kwargs(verrors, data, schema, user.pw_dir)
        known_hosts_location = known_hosts_path

    remote_path: str = data.get("remotepath") or ""
    if not remote_path:
        verrors.add(f"{schema}.remotepath", "This field is required")

    if not (data["enabled"] and connect_kwargs):
        return

    if "known_hosts" not in connect_kwargs:
        known_hosts = get_known_hosts(
            verrors,
            schema,
            known_hosts_path,
            ssh_dir_path,
            data["ssh_keyscan"],
            connect_kwargs["host"],
            int(connect_kwargs["port"]),
            user.pw_uid,
            user.pw_gid,
        )
        if known_hosts is not None:
            connect_kwargs["known_hosts"] = known_hosts
            known_hosts_location = known_hosts_path

    verrors.check()

    if data["validate_rpath"]:
        validate_remote_path(verrors, schema, connect_kwargs, remote_path)
    elif not host_key_is_known(
        connect_kwargs["known_hosts"], connect_kwargs["host"], int(connect_kwargs["port"])
    ):
        verrors.add(
            f"{schema}.remotehost",
            f"Host key not found in {known_hosts_location}",
            CallError.ESSLCERTVERIFICATIONERROR,
        )


async def validate_rsync_task(
    part: RsyncTaskServicePart, data: dict[str, Any], schema: str, options: RsyncTaskOptions
) -> tuple[ValidationErrors, dict[str, Any]]:
    verrors = ValidationErrors()

    # Windows users can have spaces in their usernames
    # http://www.freebsd.org/cgi/query-pr.cgi?pr=164808

    username = data["user"]
    if " " in username:
        verrors.add(f"{schema}.user", "User names cannot have spaces")
        raise verrors

    try:
        user = await part.call2(part.s.user.get_user_obj, UserGetUserObj(username=username))
    except KeyError:
        user = None

    if not user:
        verrors.add(f"{schema}.user", f'Provided user "{username}" does not exist')
        raise verrors

    await part.validate_path_field(data, schema, verrors, split_path=True)
    if data["enabled"] and data["direction"] == "PULL" and not options.force_path_conflicts:
        await part.call2(part.s.filesystem.compatibility.validate_path, verrors, data["path"], "rsynctask")

    for i, arg in enumerate(data["extra"]):
        try:
            shlex.split(arg)
        except ValueError as e:
            verrors.add(f"{schema}.extra.{i}", f"Please specify valid value: {e}")

    match data["mode"]:
        case "MODULE":
            if not data["remotehost"]:
                verrors.add(f"{schema}.remotehost", "This field is required")

            if not data["remotemodule"]:
                verrors.add(f"{schema}.remotemodule", "This field is required")

            if data["ssh_credentials"]:
                verrors.add(f"{schema}.ssh_credentials", "SSH credentials can't be used when mode is MODULE")

        case "SSH":
            await validate_ssh_task(part, verrors, data, schema, user)

    data.pop("validate_rpath", None)
    data.pop("ssh_keyscan", None)

    return verrors, data
