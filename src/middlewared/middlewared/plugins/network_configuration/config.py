from __future__ import annotations

import ipaddress
from typing import Any

from middlewared.api.base import dump, updated
from middlewared.api.current import NetworkConfigurationEntry, NetworkConfigurationUpdate, ServiceVerb
from middlewared.plugins.network_.common import DEFAULT_NETWORK_DOMAIN
from middlewared.service import ConfigServicePart
import middlewared.sqlalchemy as sa
from middlewared.utils.directoryservices.constants import DSStatus, DSType
from middlewared.utils.lang import undefined

from .hosts import read_etc_hosts_file
from .validation import validate_general_settings


class NetworkConfigurationModel(sa.Model):
    __tablename__ = "network_globalconfiguration"

    id = sa.Column(sa.Integer(), primary_key=True)
    gc_hostname = sa.Column(sa.String(120), default="nas")
    gc_hostname_b = sa.Column(sa.String(120), nullable=True)
    gc_domain = sa.Column(sa.String(120), default=DEFAULT_NETWORK_DOMAIN)
    gc_ipv4gateway = sa.Column(sa.String(42), default="")
    gc_ipv6gateway = sa.Column(sa.String(45), default="")
    gc_nameserver1 = sa.Column(sa.String(45), default="")
    gc_nameserver2 = sa.Column(sa.String(45), default="")
    gc_nameserver3 = sa.Column(sa.String(45), default="")
    gc_httpproxy = sa.Column(sa.String(255))
    gc_hosts = sa.Column(sa.JSON(list))
    gc_domains = sa.Column(sa.Text(), default="")
    gc_service_announcement = sa.Column(sa.JSON(dict), default={"mdns": True, "wsdd": True, "netbios": False})
    gc_hostname_virtual = sa.Column(sa.String(120), nullable=True)
    gc_activity = sa.Column(sa.JSON(dict))


class NetworkConfigurationConfigServicePart(ConfigServicePart[NetworkConfigurationEntry]):
    _datastore = "network.globalconfiguration"
    _datastore_prefix = "gc_"
    _entry = NetworkConfigurationEntry

    async def extend(self, data: dict[str, Any]) -> dict[str, Any]:
        # `hostname_local` names this machine on both an HA node and a single system.
        data["hostname_local"] = data["hostname"]

        if not await self.middleware.call("system.is_ha_capable"):
            data["hostname_b"] = None
            data["hostname_virtual"] = None
        elif await self.middleware.call("failover.node") == "B":
            data["hostname_local"] = data["hostname_b"]

        data["domains"] = data["domains"].split()

        data["state"] = {
            "ipv4gateway": "",
            "ipv6gateway": "",
            "nameserver1": "",
            "nameserver2": "",
            "nameserver3": "",
            "hosts": await self.to_thread(read_etc_hosts_file),
        }
        summary = await self.call2(self.s.network.general.summary)
        for default_route in summary.default_routes:
            try:
                ipaddress.IPv4Address(default_route)
            except ValueError:
                if not data["state"]["ipv6gateway"]:
                    data["state"]["ipv6gateway"] = default_route
            else:
                if not data["state"]["ipv4gateway"]:
                    data["state"]["ipv4gateway"] = default_route
        for i, nameserver in enumerate(summary.nameservers[:3]):
            data["state"][f"nameserver{i + 1}"] = nameserver

        return data

    async def do_update(self, data: NetworkConfigurationUpdate) -> NetworkConfigurationEntry:
        old = await self.config()
        new = updated(old, data)
        if data.service_announcement is not undefined:
            new = updated(new, service_announcement=updated(old.service_announcement, data.service_announcement))
        if new == old:
            return old

        verrors = await validate_general_settings(self, data, "global_configuration_update")

        filters = [
            ["OR", [("options.timemachine", "=", True), ("purpose", "=", "TIMEMACHINE_SHARE")]],
            ["enabled", "=", True],
        ]
        if not new.service_announcement.mdns and await self.middleware.call(
            "sharing.smb.query", filters, {"select": ["enabled", "timemachine", "purpose"]}
        ):
            verrors.add(
                "global_configuration_update.service_announcement.mdns",
                "NAS is configured as a time machine target. mDNS is required.",
            )

        lhost_changed = rhost_changed = False
        this_node = await self.middleware.call("failover.node")
        if this_node in ("MANUAL", "A"):
            lhost_changed = old.hostname != new.hostname
            rhost_changed = bool(old.hostname_b) and old.hostname_b != new.hostname_b
        elif this_node == "B":
            lhost_changed = old.hostname_b != new.hostname_b
            rhost_changed = old.hostname != new.hostname

        domainname_changed = new.domain != old.domain
        vhost_changed = bool(old.hostname_virtual) and old.hostname_virtual != new.hostname_virtual

        if vhost_changed or lhost_changed or rhost_changed or domainname_changed:
            ds = await self.middleware.call("directoryservices.status")
            ds_joined = ds["type"] in (DSType.AD.value, DSType.IPA.value)

            if vhost_changed or lhost_changed or rhost_changed:
                local_schema = "global_configuration_update.hostname"
                remote_schema = "global_configuration_update.hostname_b"
                if this_node == "B":
                    local_schema, remote_schema = remote_schema, local_schema

                if vhost_changed:
                    schema = "global_configuration_update.hostname_virtual"
                elif lhost_changed:
                    schema = local_schema
                else:
                    schema = remote_schema

                if ds_joined and ds["status"] != DSStatus.JOINING.name:
                    verrors.add(
                        schema,
                        "You cannot change this parameter after TrueNAS joins a domain. "
                        "To change it, first leave the domain cleanly. "
                        "Then change the parameter and rejoin the domain.",
                    )

            if domainname_changed and ds_joined and ds["status"] == DSStatus.HEALTHY.name:
                verrors.add(
                    "global_configuration_update.domain",
                    "You cannot change this parameter after TrueNAS joins a domain.",
                )

        verrors.check()

        db_payload = dump(new)
        for key in ("id", "hostname_local", "state"):
            db_payload.pop(key)
        db_payload["domains"] = " ".join(new.domains)
        await self.middleware.call(
            "datastore.update", self._datastore, old.id, db_payload, {"prefix": self._datastore_prefix}
        )
        if new.activity != old.activity:
            # Unlike the activities checked on each request, truenas-connectd stays connected until it is stopped.
            # Do it before the steps below, which may raise.
            await self.call2(self.s.tn_connect.connectd_sync)

        service_actions: set[tuple[str, ServiceVerb]] = set()
        if lhost_changed:
            await self.middleware.call("etc.generate", "hostname")
            service_actions.add(("nscd", "RELOAD"))

        if rhost_changed:
            try:
                await self.middleware.call("failover.call_remote", "etc.generate", ["hostname"])
            except Exception:
                self.logger.warning("Failed to set hostname on standby storage controller", exc_info=True)

        licensed = await self.middleware.call("failover.licensed")
        if lhost_changed or rhost_changed or domainname_changed or new.hosts != old.hosts:
            await self.middleware.call("etc.generate", "hosts")
            service_actions.add(("nscd", "RELOAD"))
            if licensed:
                try:
                    await self.middleware.call("failover.call_remote", "etc.generate", ["hosts"])
                except Exception:
                    self.logger.warning("Unexpected failure updating /etc/hosts on standby controller", exc_info=True)

        if (new.domains, new.nameserver1, new.nameserver2, new.nameserver3) != (
            old.domains,
            old.nameserver1,
            old.nameserver2,
            old.nameserver3,
        ):
            await self.middleware.call("dns.sync")
            service_actions.add(("nscd", "RELOAD"))
            if licensed:
                try:
                    await self.middleware.call("failover.call_remote", "dns.sync")
                except Exception:
                    self.logger.warning("Failed to generate resolv.conf on standby storage controller", exc_info=True)

            await self.middleware.call("system.reload_cli")

        if (new.ipv4gateway, new.ipv6gateway) != (old.ipv4gateway, old.ipv6gateway):
            await self.call2(self.s.route.sync)
            if licensed:
                try:
                    await self.middleware.call("failover.call_remote", "route.sync")
                except Exception:
                    self.logger.warning("Failed to generate routes on standby storage controller", exc_info=True)

        # Kerberized NFS binds its principal to the host and domain names.
        if lhost_changed or vhost_changed or domainname_changed:
            if await self.middleware.call("kerberos.keytab.has_nfs_principal"):
                service_actions.add(("nfs", "RESTART"))

        if new.httpproxy != old.httpproxy:
            await self.middleware.call(
                "core.event_send", "network.config", "CHANGED", {"data": {"httpproxy": new.httpproxy}}
            )
            if (await self.call2(self.s.docker.config)).pool:
                service_actions.add(("docker", "RESTART"))

        if new.activity != old.activity:
            await self.call2(self.s.zettarepl.update_tasks)

        for service, verb in service_actions:
            await (await self.call2(self.s.service.control, verb, service)).wait(raise_error=True)

        # truenas-discoveryd reads the hostname and every announcement flag from one config file, so it restarts
        # on every change.
        await self.call2(self.s.network.configuration.toggle_announcement)

        if new.activity != old.activity:
            await self.call2(self.s.tn_connect.connectd_check_denied)

        return await self.config()
