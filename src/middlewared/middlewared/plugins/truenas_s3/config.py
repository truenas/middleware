"""The S3 service's global configuration and the render feed."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import ipaddress
import os
import string
from typing import TYPE_CHECKING, Any, cast

from truenas_pylicensed.features import LicenseFeature

from middlewared.alert.source.truenas_s3 import S3BucketDatasetMissingAlert
from middlewared.api import api_method
from middlewared.api.base import dump, updated, validate
from middlewared.api.current import (
    InterfaceIPInUseOptions,
    S3AccesskeyEntry,
    S3BindipChoicesArgs,
    S3BindipChoicesResult,
    S3Entry,
    S3GrantEntry,
    S3Listener,
    S3Update,
    S3UpdateArgs,
    S3UpdateResult,
    SharingS3Entry,
    ZFSResourceQuery,
)
from middlewared.plugins.zfs.exceptions import ZFSPathNotFoundException
from middlewared.service import SystemServicePart, SystemServiceService, ValidationErrors, private
import middlewared.sqlalchemy as sa
from middlewared.utils.crypto import generate_token, ssl_uuid4

from .accesskey_crud import S3AccesskeyService
from .grants import grant_label, grant_principals, label_grants, principal_names, validate_grants
from .lifecycle import MISSING_ALERT, apply_require_nts, render_and_apply

if TYPE_CHECKING:
    from middlewared.main import Middleware

__all__ = ("S3Service",)

OWNER_ID_SEED_BYTES = 28
"""The seed is 56 hex digits. generate_token returns two hex digits per byte."""

MAX_LISTENERS = 8
"""The daemon's ceiling on listen addresses, plaintext and TLS together."""

MAX_SERVERS = 12
"""The daemon's ceiling on reactor threads."""

BASE_HOST_CHARS = frozenset(string.ascii_lowercase + string.digits + ".-")
"""The daemon's base-host grammar: lowercase DNS name bytes and nothing else."""

NUMERIC_HOST_CHARS = frozenset(string.digits + ".")
"""A name of only these is an address-shaped literal, never a DNS base."""

VERSION_TOKEN_CHARS = frozenset(string.ascii_letters + string.digits + "._+-")
"""The daemon's `truenas_version` grammar: a version-shaped token."""


class S3Model(sa.Model):
    __tablename__ = "services_truenas_s3"

    id = sa.Column(sa.Integer(), primary_key=True)
    listeners = sa.Column(sa.JSON(list), default=[])
    servers = sa.Column(sa.Integer(), default=1)
    certificate_id = sa.Column(sa.ForeignKey("system_certificate.id"), index=True, nullable=True)
    require_tls = sa.Column(sa.Boolean(), default=True)
    tls_min_version = sa.Column(sa.String(16), default="TLSv1.2")
    region = sa.Column(sa.String(120), default="")
    log_level = sa.Column(sa.String(16), default="NOTICE")
    default_audit = sa.Column(sa.JSON(list), default=[])
    default_audit_overflow = sa.Column(sa.String(16), default="DROP")
    global_grants = sa.Column(sa.JSON(list), default=[])
    managed_root_dataset = sa.Column(sa.String(255), default="")
    # per-appliance identities, generated on first read and never exposed through the API
    host_id = sa.Column(sa.String(64), default="")
    owner_id_seed = sa.Column(sa.String(64), default="")


@dataclass(frozen=True, slots=True, kw_only=True)
class RenderedGrant:
    """One [grant …] section: the heading, minus its brackets, and the row."""

    heading: str
    grant: S3GrantEntry


@dataclass(frozen=True, slots=True, kw_only=True)
class RenderedBucket:
    """A bucket beside what the render adds to it."""

    entry: SharingS3Entry
    mountpoint: str
    grants: list[RenderedGrant]


@dataclass(frozen=True, slots=True, kw_only=True)
class RenderData:
    """Everything the etc templates read, gathered once per generate."""

    config: S3Entry
    host_id: str
    owner_id_seed: str
    truenas_version: str
    listen: str
    listen_tls: str
    base_hosts: str
    tls_cert: str | None
    tls_key: str | None
    global_grants: list[RenderedGrant]
    buckets: list[RenderedBucket]
    accesskeys: list[S3AccesskeyEntry]
    secrets: dict[str, str | None]
    """Each key's secret by access key id."""
    audit_supported: bool


def _listen_text(listeners: Sequence[S3Listener], require_tls: bool) -> tuple[str, str]:
    """[server] listen and listen_tls, comma separated, IPv6 in brackets."""
    if not listeners:
        listeners = [S3Listener(address="0.0.0.0", tls=require_tls)]
    plain: list[str] = []
    secure: list[str] = []
    for listener in listeners:
        ip, port = listener.address, listener.port
        text = f"[{ip}]:{port}" if isinstance(ipaddress.ip_address(ip), ipaddress.IPv6Address) else f"{ip}:{port}"
        (secure if listener.tls or require_tls else plain).append(text)
    return ", ".join(plain), ", ".join(secure)


def _base_hosts(*names: str | None) -> str:
    """[server] base_hosts: the DNS bases for virtual-hosted requests, derived
    from the system hostname. Names outside the daemon's grammar are dropped."""
    hosts: list[str] = []
    for name in names:
        host = (name or "").lower().removesuffix(".")
        if (
            not host
            or host.startswith(".")
            or host.endswith(".")
            or not set(host) <= BASE_HOST_CHARS
            or set(host) <= NUMERIC_HOST_CHARS
            or host in hosts
        ):
            continue
        hosts.append(host)
    return ", ".join(hosts)


def _version_token(version: str) -> str:
    """The appliance release for `truenas_version`. Omitted when it does not
    fit the daemon's version-token grammar."""
    return version if 0 < len(version) <= 64 and set(version) <= VERSION_TOKEN_CHARS else ""


def _rendered_grants(grants: Sequence[S3GrantEntry], bucket: str) -> list[RenderedGrant]:
    """Each grant under its section heading. Colliding labels are suffixed
    with their xid so the headings stay unique."""
    by_principal: dict[tuple[str, int | None], S3GrantEntry] = {}
    for grant in grants:
        by_principal[(grant.principal_type, grant.xid)] = grant
    labels = {
        key: grant_label(grant) for key, grant in by_principal.items() if grant.principal_type != "EVERYONE"
    }
    # repeat until the headings are unique: a suffixed label can collide with a literal one
    while True:
        groups: dict[tuple[str, str], list[tuple[str, int | None]]] = {}
        for key, label in labels.items():
            groups.setdefault((key[0], label), []).append(key)
        collided = [keys for keys in groups.values() if len(keys) > 1]
        if not collided:
            break
        for keys in collided:
            for key in keys:
                labels[key] = f"{labels[key]} ({key[1]})"
    rows = []
    for key, grant in by_principal.items():
        if grant.principal_type == "EVERYONE":
            heading = f'grant everyone "{bucket}"'
        else:
            heading = f'grant {grant.principal_type.lower()} "{labels[key]}" "{bucket}"'
        rows.append(RenderedGrant(heading=heading, grant=grant))
    return rows


class S3ConfigPart(SystemServicePart[S3Entry]):
    _datastore = "services.truenas_s3"
    _entry = S3Entry
    _service = "s3"

    async def config(self) -> S3Entry:
        # the base get-or-insert creates the row the identities are stored in
        entry = await super().config()
        await self._identity()
        return entry

    async def extend(self, data: dict[str, Any]) -> dict[str, Any]:
        """Converts the nested rows to `S3Listener` and `S3GrantEntry`."""
        if isinstance(data.get("certificate"), dict):
            data["certificate"] = data["certificate"]["id"]
        for key in ("host_id", "owner_id_seed"):
            data.pop(key, None)
        data["listeners"] = [validate(S3Listener, row) for row in data["listeners"]]
        names = await principal_names(self.middleware, grant_principals(data["global_grants"]))
        data["global_grants"] = label_grants(data["global_grants"], names)
        return data

    async def _identity(self) -> dict[str, str]:
        """host_id and owner_id_seed, generated on first use."""
        row = await self.middleware.call("datastore.config", self._datastore)
        update = {}
        if not row["host_id"]:
            update["host_id"] = str(ssl_uuid4())
        if not row["owner_id_seed"]:
            update["owner_id_seed"] = generate_token(OWNER_ID_SEED_BYTES)
        if update:
            await self.middleware.call("datastore.update", self._datastore, row["id"], update)
            row.update(update)
        return {"host_id": row["host_id"], "owner_id_seed": row["owner_id_seed"]}

    async def bindip_choices(self) -> dict[str, str]:
        # static addresses, loopbacks and wildcards
        choices = await self.call2(
            self.s.interface.ip_in_use,
            InterfaceIPInUseOptions(static=True, loopback=True, any=True, ipv4=True, ipv6=True),
        )
        return {d.address: d.address for d in choices}

    async def do_update(self, data: S3Update) -> S3Entry:
        old = await self.config()
        new = updated(old, data)
        verrors = ValidationErrors()

        listeners = new.listeners
        if len(listeners) > MAX_LISTENERS:
            verrors.add("s3_update.listeners", f"The S3 service listens on at most {MAX_LISTENERS} addresses.")
        choices = await self.bindip_choices()
        seen: set[tuple[str, int]] = set()
        for i, listener in enumerate(listeners):
            if listener.address not in choices:
                verrors.add(
                    f"s3_update.listeners.{i}.address",
                    f"Cannot use {listener.address}. Please provide a valid ip address.",
                )
            # a duplicate address would bind twice
            if (listener.address, listener.port) in seen:
                verrors.add(f"s3_update.listeners.{i}", "The same address and port may only be listed once.")
            seen.add((listener.address, listener.port))
            verrors.extend(
                await self.call2(
                    self.s.port.validate_port, f"s3_update.listeners.{i}.port", listener.port, listener.address, "s3"
                )
            )
        if not listeners:
            verrors.extend(
                await self.call2(self.s.port.validate_port, "s3_update.listeners", 9000, "0.0.0.0", "s3")
            )
        if new.require_tls:
            for i, listener in enumerate(listeners):
                if not listener.tls:
                    verrors.add(
                        f"s3_update.listeners.{i}.tls",
                        "This address cannot be served in plaintext while `require_tls` is enabled.",
                    )
        if (new.require_tls or any(listener.tls for listener in listeners)) and await self.effective_certificate(
            new.certificate
        ) is None:
            verrors.add(
                "s3_update.certificate",
                "A listener served over TLS needs a certificate, and no UI certificate is set to fall back on.",
            )

        # more threads than CPUs only costs memory
        ceiling = min(os.cpu_count() or 1, MAX_SERVERS)
        if new.servers > ceiling:
            verrors.add("s3_update.servers", f"This system serves with at most {ceiling} reactor threads.")

        if new.certificate is not None:
            cert_verrors = await self.call2(
                self.s.certificate.cert_services_validation, new.certificate, "s3_update.certificate", False
            )
            if cert_verrors:
                verrors.extend(cert_verrors)

        if new.default_audit or new.default_audit_overflow != "DROP":
            entitlement = await self.call2(self.s.truenas.entitlements.check, LicenseFeature.S3_AUDIT)
            if not entitlement.entitled:
                verrors.add("s3_update.default_audit", entitlement.message)

        if new.managed_root_dataset:
            await self._validate_managed_root(new.managed_root_dataset, verrors)

        await validate_grants(self.middleware, "s3_update.global_grants", new.global_grants, verrors)
        verrors.check()

        if new.certificate is not None and new.certificate != old.certificate:
            # the certificate files must exist before the daemon is pointed at them
            await (await self.call2(self.s.service.control, "START", "ssl")).wait(raise_error=True)

        update = dump(new, exclude={"id"})
        update["global_grants"] = [dump(g, exclude={"name"}) for g in new.global_grants]
        # dedupe keeping order: the daemon refuses a repeated action
        if isinstance(update["default_audit"], list):
            update["default_audit"] = list(dict.fromkeys(update["default_audit"]))
        await self.middleware.call("datastore.update", self._datastore, old.id, update)
        await render_and_apply(self.middleware)
        return await self.config()

    async def _validate_managed_root(self, dataset: str, verrors: ValidationErrors) -> None:
        """The managed root must exist. Checked here so an S3 client never hits the error."""
        field = "s3_update.managed_root_dataset"
        try:
            rows = await self.call2(
                self.s.zfs.resource.list_impl, ZFSResourceQuery(paths=[dataset], properties=None)
            )
        except ZFSPathNotFoundException:
            rows = []
        if not rows:
            verrors.add(field, f"{dataset!r} does not exist.")
        elif rows[0]["type"] != "FILESYSTEM":
            verrors.add(field, f"{dataset!r} is a volume, not a dataset.")

    async def effective_certificate(self, cert_id: int | None) -> int | None:
        """The chosen certificate, or the UI's when none is chosen."""
        if cert_id is not None:
            return cert_id
        return (await self.call2(self.s.system.general.config)).ui_certificate

    async def certificate_paths(self, cert_id: int | None) -> tuple[str | None, str | None]:
        """Paths of the certificate pair, or nothing when none is chosen."""
        if cert_id is None:
            return None, None
        cert = await self.call2(self.s.certificate.get_instance, cert_id)
        return cert.certificate_path, cert.privatekey_path

    async def render_data(self) -> RenderData:
        """Everything the etc templates read, gathered once per generate. A bucket
        whose dataset is gone is still rendered, so the daemon answers 503 for it,
        and an alert is raised."""
        config = await self.config()
        identity = await self._identity()
        tls_cert, tls_key = await self.certificate_paths(await self.effective_certificate(config.certificate))
        listen, listen_tls = _listen_text(config.listeners, config.require_tls)
        if not listen_tls:
            tls_cert = tls_key = None

        # the virtual hostname is the one clients reach an HA pair by
        net = await self.call2(self.s.network.configuration.config)
        host = net.hostname_virtual or net.hostname
        domain = net.domain
        base_hosts = _base_hosts(host, f"{host}.{domain}" if host and domain else None)

        # the release the SOSAPI ModelName names
        truenas_version = _version_token(await self.middleware.call("system.version_short"))

        buckets = cast(list[SharingS3Entry], await self.call2(self.s.sharing.s3.query))
        datasets = (
            {
                row["name"]: row
                for row in await self.call2(
                    self.s.zfs.resource.list_impl,
                    ZFSResourceQuery(paths=[b.dataset for b in buckets], properties=["mountpoint", "mounted"]),
                )
            }
            if buckets
            else {}
        )

        rendered_buckets = []
        # `mounted` rather than the mountpoint: an unmounted dataset still reports one.
        # DATASET buckets get no backup.
        backed_up: dict[str, str] = {}
        for bucket in buckets:
            live = datasets.get(bucket.dataset)
            mountpoint = live["properties"]["mountpoint"]["value"] if live else None
            if not mountpoint or not mountpoint.startswith("/"):
                mountpoint = f"/mnt/{bucket.dataset}"
            elif bucket.layout == "BUCKET" and live is not None and live["properties"]["mounted"]["raw"] == "yes":
                backed_up[bucket.dataset] = mountpoint
            if bucket.enabled and live is None:
                await self.call2(
                    self.s.alert.oneshot_create,
                    S3BucketDatasetMissingAlert(id=bucket.id, name=bucket.name, dataset=bucket.dataset),
                )
            else:
                await self.call2(self.s.alert.oneshot_delete, MISSING_ALERT, bucket.id)
            rendered_buckets.append(
                RenderedBucket(entry=bucket, mountpoint=mountpoint, grants=_rendered_grants(bucket.grants, bucket.name))
            )

        await self.call2(self.s.sharing.s3.reconcile_config_backups, backed_up)

        accesskeys: list[S3AccesskeyEntry] = await self.call2(self.s.s3.accesskey.query)
        for key in accesskeys:
            if key.status == "USER_MISSING" and not key.local:
                # a directory account that does not resolve now renders disabled until a later render finds it
                self.logger.warning(
                    "s3: access key %s belongs to a directory services account that does not resolve, rendered "
                    "disabled",
                    key.access_key,
                )

        return RenderData(
            config=config,
            host_id=identity["host_id"],
            owner_id_seed=identity["owner_id_seed"],
            truenas_version=truenas_version,
            listen=listen,
            listen_tls=listen_tls,
            base_hosts=base_hosts,
            tls_cert=tls_cert,
            tls_key=tls_key,
            global_grants=_rendered_grants(config.global_grants, "*"),
            buckets=rendered_buckets,
            accesskeys=accesskeys,
            secrets=await self.call2(self.s.s3.accesskey.secrets),
            audit_supported=(await self.call2(self.s.truenas.entitlements.check, LicenseFeature.S3_AUDIT)).entitled,
        )


class S3Service(SystemServiceService[S3Entry]):
    class Config:
        service = "s3"
        service_verb = "reload"
        datastore = "services.truenas_s3"
        cli_namespace = "service.s3"
        role_prefix = "SHARING_S3"
        generic = True
        entry = S3Entry

    def __init__(self, middleware: Middleware) -> None:
        super().__init__(middleware)
        self._svc_part = S3ConfigPart(self.context)
        self.accesskey = S3AccesskeyService(middleware)

    async def config(self) -> S3Entry:
        return await self._svc_part.config()

    @api_method(S3UpdateArgs, S3UpdateResult, audit="Update S3 configuration", check_annotations=True)
    async def do_update(self, data: S3Update) -> S3Entry:
        """
        Update the S3 service configuration.

        Changing the listeners, the reactor thread count or the region restarts
        the S3 service. Changing ``require_tls`` restarts it too if ``listeners``
        is empty. Every other change applies with a reload, the certificate
        included.
        """
        return await self._svc_part.do_update(data)

    @api_method(S3BindipChoicesArgs, S3BindipChoicesResult, check_annotations=True)
    async def bindip_choices(self) -> dict[str, str]:
        """
        Returns the IP addresses a listener may name.
        """
        return await self._svc_part.bindip_choices()

    @private
    async def render_data(self) -> RenderData:
        return await self._svc_part.render_data()

    @private
    async def effective_certificate(self, cert_id: int | None) -> int | None:
        return await self._svc_part.effective_certificate(cert_id)

    @private
    async def reconfigure(self, force_restart: bool = False) -> str | None:
        """Re-render the S3 service's files and reload or restart it as the change requires."""
        return await render_and_apply(self.middleware, force_restart=force_restart)

    @private
    async def apply_require_nts(self) -> str | None:
        """Restart the S3 service under a changed `require_nts` once chronyd follows a source again."""
        return await apply_require_nts(self.middleware)
