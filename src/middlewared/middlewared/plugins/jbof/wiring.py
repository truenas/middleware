import asyncio
import os
import subprocess
import time

from truenas_pyenclosure.errors import JbofError, RequestRefusedError
from truenas_pyenclosure.jbof import Workaround

from middlewared.service import CallError, Service, job, private

from .functions import (
    decode_static_ip,
    get_sys_class_nvme,
    initiator_ip_from_jbof_static_ip,
    initiator_static_ip,
    jbof_static_ip,
    jbof_static_ip_from_initiator_ip,
    open_shelf,
    read_ports,
    static_ip_netmask_int,
    static_ip_netmask_str,
    static_mtu,
)


def find_links(shelf):
    """Return the names of the ports that have a link. There are none when the shelf refuses the request."""
    try:
        return {port.name for port in shelf.ports() if port.link_is_up}
    except RequestRefusedError:
        return set()


def find_jbof_ips(interfaces, shelf_index):
    """Return the shelf's end of each of these RDMA interfaces that belongs to the shelf."""
    result = []
    for interface in interfaces:
        value = decode_static_ip(interface["address"])
        if value and value[0] == shelf_index:
            result.append(jbof_static_ip_from_initiator_ip(interface["address"]))
    return result


# The part of the service that connects the drives of a JBOF to this system. In all methods `jbof` is a row of
# `jbof.query`, or the row that `jbof.create` is about to add. It has the password of the shelf, so never send it to
# the other controller.
class JBOFService(Service):
    class Config:
        cli_private = True

    # Number of seconds we need to wait for a ES24N to start responding on
    # a newly configured IP
    JBOF_CONFIG_DELAY_SECS = 20

    # A shelf answers that a restart or a power cycle is done before its drives can be reached again.
    SHELF_RECOVERY_SECS = 30

    # Seconds between attempts to connect a JBOF's drives, when retrying. After a JBOF has been
    # unreachable, the host's persistent controllers to it reconnect every 10 seconds, and nvme
    # connect-all fails while the discovery controller is between attempts.
    NVME_CONNECT_RETRY_SECS = 5

    @private
    async def hardwire_dataplane(self, jbof, schema, verrors):
        """Hardware the dataplane interfaces of the specified JBOF.

        Configure the data plane network interfaces on the JBOF to
        previously determined subnets.

        Then attempt to connect using all the available RDMA capable
        interfaces.
        """
        await self.middleware.call("jbof.hardwire_shelf", jbof)
        await self.middleware.call("jbof.hardwire_host", jbof, schema, verrors)
        if not verrors:
            # Recover the drives before attach_drives, so that each controller
            # sees the full drive set.
            await self.middleware.call("jbof.recover_missing_drives", jbof)
            await self.middleware.call("jbof.attach_drives", schema, verrors)

    @private
    def hardwire_shelf(self, jbof):
        shelf = open_shelf(jbof)
        ports = shelf.ports()

        # Modify all the interfaces
        for eth_index, port in enumerate(ports):
            address = jbof_static_ip(jbof["index"], eth_index)
            try:
                shelf.set_port(port.name, address=address, netmask=static_ip_netmask_str(address), mtu=static_mtu())
            except RequestRefusedError as e:
                # When the port does not have its address, hardwire_host makes jbof.create fail.
                self.logger.warning("JBOF refused the settings of port %s: %s", port.name, e)

        # Wait for all previously up interfaces to come up again
        missing = {port.name for port in ports if port.link_is_up}
        retries = 0
        while retries < self.JBOF_CONFIG_DELAY_SECS and missing:
            missing -= find_links(shelf)
            time.sleep(1)
            retries += 1
        if missing:
            self.logger.debug("Timed-out waiting for interfaces to come up")
            # Allow this to continue as we still might manage to ping it.
        else:
            self.logger.debug("Configured JBOF #%r", jbof["index"])

    @private
    async def hardwire_shelves(self):
        """Apply the expected datapath IPs to all configured shelves, and return the failures."""
        failures = []
        jbofs = await self.middleware.call("jbof.query")
        if jbofs:
            exceptions = await asyncio.gather(
                *[self.middleware.call("jbof.hardwire_shelf", jbof) for jbof in jbofs], return_exceptions=True
            )
            for jbof, exc in zip(jbofs, exceptions):
                if isinstance(exc, Exception):
                    failures.append(f"JBOF {jbof['description']!r} ({jbof['mgmt_ip1']}): failed to hardwire: {exc}")
                else:
                    self.logger.info("Successfully hardwired JBOF %r (index %r)", jbof["description"], jbof["index"])

            if failures:
                self.logger.error(f"Failure hardwiring JBOFs: {', '.join(failures)}")
        return failures

    @private
    def unwire_shelf(self, jbof):
        shelf = open_shelf(jbof)
        for port in shelf.ports():
            try:
                shelf.reset_port(port.name)
            except RequestRefusedError as e:
                self.logger.warning("JBOF refused to reset port %s: %s", port.name, e)

    @private
    async def hardwire_host(self, jbof, schema, verrors):
        """Discover which direct links exist to the specified expansion shelf."""
        # See how many interfaces are available on the expansion shelf
        shelf_index = jbof["index"]
        ports = await self.middleware.run_in_thread(read_ports, jbof)
        shelf_ip_to_mac = {address: port.mac_address for port in ports for address in port.addresses}

        # Setup a dict with the expected IP pairs
        shelf_ip_to_host_ip = {}
        for idx in range(len(ports)):
            shelf_ip_to_host_ip[jbof_static_ip(shelf_index, idx)] = initiator_static_ip(shelf_index, idx)

        # Let's check that we have the expected hardwired IPs on the shelf
        if set(shelf_ip_to_mac) != set(shelf_ip_to_host_ip):
            # This should not happen
            verrors.add(
                schema, f"JBOF does not have expected IPs.Expected: {shelf_ip_to_host_ip}, has: {shelf_ip_to_mac}"
            )
            return

        if await self.middleware.call("failover.licensed"):
            # HA system
            if not await self.middleware.call("failover.remote_connected"):
                verrors.add(schema, "Unable to contact other TrueNAS HA controller")
                return

            this_node = await self.middleware.call("failover.node")
            if this_node == "MANUAL":
                verrors.add(schema, "Unable to determine this controllers position in chassis")
                return

            # PLAT-1056: if any node fails to wire up after the first pass,
            # restart the data path of the shelf once and retry. The restart
            # is hoisted to this level (and run a single time) so both HA
            # nodes see the same fresh state when they re-verify.
            for outer_pass in (1, 2):
                results = await asyncio.gather(
                    *[self.hardwire_node(node, shelf_index, shelf_ip_to_mac) for node in ("A", "B")]
                )
                if all(results) or outer_pass == 2:
                    break
                if not await self.middleware.run_in_thread(self.restart_data_path, jbof):
                    break
            for node, connected_shelf_ips in zip(("A", "B"), results):
                if not connected_shelf_ips:
                    # Failed to connect any IPs => error
                    verrors.add(schema, f"Unable to communicate with the expansion shelf (node {node})")
                    return
                elif len(connected_shelf_ips) > 1:
                    # Too many connections exist (currently do not support multipath)
                    verrors.add(schema, f"Too many connections wired to the expansion shelf (node {node})")
                    return
                self.logger.debug("Configured node %r: %r", node, connected_shelf_ips)
        else:
            # PLAT-1056: same retry-with-restart pattern for the single-node case.
            for outer_pass in (1, 2):
                connected_shelf_ips = await self.hardwire_node("", shelf_index, shelf_ip_to_mac)
                if connected_shelf_ips or outer_pass == 2:
                    break
                if not await self.middleware.run_in_thread(self.restart_data_path, jbof):
                    break
            if not connected_shelf_ips:
                # Failed to connect any IPs => error
                verrors.add(schema, "Unable to communicate with the expansion shelf")
                return
            elif len(connected_shelf_ips) > 1:
                # Too many connections exist (currently do not support multipath)
                verrors.add(schema, "Too many connections wired to the expansion shelf")
                return
            self.logger.debug("Configured node: %r", connected_shelf_ips)

    @private
    def restart_data_path(self, jbof):
        """
        Restart everything in the shelf between its ports and its drives, so that the caller can try again to reach it.

        Return False if this shelf does not need this workaround.
        """
        try:
            shelf = open_shelf(jbof)
            if Workaround.RESTART_DATA_PATH not in shelf.workarounds:
                return False
            self.logger.info("Restarting the data path of the JBOF and retrying")
            shelf.restart_data_path()
        except JbofError as e:
            # A part of it can have restarted, so it is still worth to try again
            self.logger.warning("Failed to restart the data path of the JBOF: %s", e)
        time.sleep(self.SHELF_RECOVERY_SECS)
        return True

    @private
    async def find_missing_drives(self, jbof_ips, nqns):
        """
        Run nvme discover from this host against each of the given fabric
        IPs and return the NQNs that are missing from at least one path's
        discovery log.

        Each controller in an HA pair only has working RDMA routes to its own
        configured initiator-IP set, so this method must be invoked separately
        on each controller (locally + via failover.call_remote for the peer).
        """
        missing = set()
        for ip in jbof_ips:
            try:
                proc = await asyncio.create_subprocess_exec(
                    "nvme",
                    "discover",
                    "-t",
                    "rdma",
                    "-a",
                    ip,
                    "-s",
                    "4420",
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
            except Exception:
                self.logger.warning(
                    "nvme discover against %s failed to spawn during drive recovery check",
                    ip,
                    exc_info=True,
                )
                continue
            try:
                out, _ = await asyncio.wait_for(proc.communicate(), timeout=30)
            except asyncio.TimeoutError:
                self.logger.warning(
                    "nvme discover against %s timed out during drive recovery check",
                    ip,
                )
                try:
                    proc.kill()
                    await proc.wait()
                except ProcessLookupError:
                    pass
                continue
            except Exception:
                self.logger.warning(
                    "nvme discover against %s failed during drive recovery check",
                    ip,
                    exc_info=True,
                )
                continue
            advertised = set()
            for line in out.decode(errors="replace").splitlines():
                line = line.strip()
                if line.startswith("subnqn:"):
                    advertised.add(line.split(":", 1)[1].strip())
            missing.update(set(nqns) - advertised)
        return sorted(missing)

    @private
    async def recover_missing_drives(self, jbof):
        """
        Power-cycle each drive that the shelf has, but whose NQN is not in the
        NVMe-oF discovery log on at least one controller's path.

        HA-aware: runs discover from both controllers' configured RDMA paths,
        and power-cycles each missing drive once (this is global and helps
        every path).
        """
        try:
            shelf = await self.middleware.run_in_thread(open_shelf, jbof)
            if Workaround.POWER_CYCLE_MISSING_DRIVES not in shelf.workarounds:
                return
            drives = await self.middleware.run_in_thread(shelf.drive_names)
        except JbofError as e:
            self.logger.warning("Could not list the drives of the JBOF: %s", e)
            return
        if not drives:
            return

        nqns = list(drives.values())
        local_ips = find_jbof_ips(await self.middleware.call("rdma.interface.query"), jbof["index"])
        missing = set(await self.middleware.call("jbof.find_missing_drives", local_ips, nqns))
        if await self.middleware.call("failover.licensed"):
            try:
                remote_ips = find_jbof_ips(
                    await self.middleware.call("failover.call_remote", "rdma.interface.query"), jbof["index"]
                )
                if remote_ips:
                    missing.update(
                        await self.middleware.call(
                            "failover.call_remote", "jbof.find_missing_drives", [remote_ips, nqns]
                        )
                    )
            except CallError as e:
                if e.errno != CallError.ENOMETHOD:
                    self.logger.warning("Failed to query missing drives on remote node", exc_info=True)
            except Exception:
                self.logger.warning("Failed to query missing drives on remote node", exc_info=True)

        bays = sorted(bay for bay, nqn in drives.items() if nqn in missing)
        if not bays:
            return
        self.logger.info(
            "jbof: %d drive(s) absent from fabric NVMe-oF discovery on at "
            "least one controller path (bays %s), power-cycling to recover",
            len(bays),
            bays,
        )
        await self.middleware.run_in_thread(self.power_cycle_drives, shelf, bays)

    @private
    def power_cycle_drives(self, shelf, bays):
        """Turn the drives in these bays off and on again, so that the shelf offers them on the network."""
        failed = set()
        # The shelf turns off one drive after the other, so it does not help to ask for several at the same time.
        for on in (False, True):
            for bay in bays:
                try:
                    shelf.set_drive_power(bay, on=on)
                except JbofError as e:
                    self.logger.warning("Failed to turn %s the drive in bay %d: %s", "on" if on else "off", bay, e)
                    failed.add(bay)
        time.sleep(self.SHELF_RECOVERY_SECS)
        if failed:
            self.logger.warning(
                "Failed to power-cycle %d of %d drive(s): bays %s", len(failed), len(bays), sorted(failed)
            )

    @private
    async def hardwire_node(self, node, shelf_index, shelf_ip_to_mac, skip_ips=[]):
        localnode = not node or node == await self.middleware.call("failover.node")
        # Next see what RDMA-capable links are available on the host
        # Also setup a map for frequent use below
        if localnode:
            links = await self.middleware.call("rdma.get_link_choices")
        else:
            try:
                links = await self.middleware.call("failover.call_remote", "rdma.get_link_choices")
            except CallError as e:
                if e.errno != CallError.ENOMETHOD:
                    raise
                self.logger.warning("Cannot hardwire remote node")
                return []

        # First check to see if any interfaces that were previously configured
        # for this shelf are no longer applicable (they might have been moved to
        # a different port on the JBOF).
        connected_shelf_ips = set()
        dirty = False
        configured_interfaces = await self.middleware.call("rdma.interface.query")
        configured_interface_names = [
            interface["ifname"] for interface in configured_interfaces if interface["node"] == node
        ]
        for interface in configured_interfaces:
            if node and node != interface["node"]:
                continue
            host_ip = interface["address"]
            shelf_ip = jbof_static_ip_from_initiator_ip(host_ip)
            value = decode_static_ip(host_ip)
            if value and value[0] == shelf_index:
                # This is supposed to be connected to our shelf.  Check connectivity.
                if await self.middleware.call(
                    "rdma.interface.ping", node, interface["ifname"], shelf_ip, shelf_ip_to_mac[shelf_ip]
                ):
                    # This config looks good, keep it.
                    connected_shelf_ips.add(shelf_ip)
                    if node:
                        self.logger.info(f"Validated existing link on node {node}: {host_ip} -> {shelf_ip}")
                    else:
                        self.logger.info(f"Validated existing link: {host_ip} -> {shelf_ip}")
                else:
                    self.logger.info("Removing RDMA interface that cannot connect to JBOF")
                    await self.middleware.call("rdma.interface.delete", interface["id"])
                    dirty = True
        for shelf_ip in shelf_ip_to_mac:
            if shelf_ip in connected_shelf_ips or shelf_ip in skip_ips:
                continue
            # Try each remaining interface
            if dirty:
                configured_interfaces = await self.middleware.call("rdma.interface.query")
                configured_interface_names = [
                    interface["ifname"] for interface in configured_interfaces if interface["node"] == node
                ]
                dirty = False
            for link in links:
                ifname = link["rdma"]
                if ifname not in configured_interface_names:
                    host_ip = initiator_ip_from_jbof_static_ip(shelf_ip)
                    payload = {
                        "ifname": ifname,
                        "address": host_ip,
                        "prefixlen": static_ip_netmask_int(),
                        "mtu": static_mtu(),
                        "check": {"ping_ip": shelf_ip, "ping_mac": shelf_ip_to_mac[shelf_ip]},
                    }
                    if node:
                        payload["node"] = node
                    if await self.middleware.call("rdma.interface.create", payload):
                        dirty = True
                        connected_shelf_ips.add(shelf_ip)
                        # break out of the ifname loop
                        if node:
                            self.logger.info(f"Created link on node {node}: {host_ip} -> {shelf_ip}")
                        else:
                            self.logger.info(f"Created link: {host_ip} -> {shelf_ip}")
                        break
        return list(connected_shelf_ips)

    @private
    async def attach_drives(self, schema, verrors, retries=0):
        """
        Attach drives from all configured JBOF expansion shelves.

        A failed connect is tried again up to `retries` times, NVME_CONNECT_RETRY_SECS apart.
        """
        if await self.middleware.call("failover.licensed"):
            # HA system
            if not await self.middleware.call("failover.remote_connected"):
                verrors.add(schema, "Unable to contact other TrueNAS HA controller")
                return

            this_node = await self.middleware.call("failover.node")
            if this_node == "MANUAL":
                verrors.add(schema, "Unable to determine this controllers position in chassis")
                return

            await asyncio.gather(*[self.attach_drives_to_node(node, retries) for node in ("A", "B")])
        else:
            await self.attach_drives_to_node("", retries)

    @private
    async def attach_drives_to_node(self, node, retries=0):
        localnode = not node or node == await self.middleware.call("failover.node")
        configured_interfaces = await self.middleware.call("rdma.interface.query")
        for interface in configured_interfaces:
            if interface["node"] != node:
                continue
            jbof_ip = jbof_static_ip_from_initiator_ip(interface["address"])
            for attempt in range(retries + 1):
                try:
                    await self.nvme_connect_on_node(jbof_ip, localnode)
                    break
                except CallError:
                    if attempt == retries:
                        raise
                    self.logger.info(
                        "%s: failed to connect NVMe drives, retrying in %d seconds",
                        jbof_ip,
                        self.NVME_CONNECT_RETRY_SECS,
                    )
                    await asyncio.sleep(self.NVME_CONNECT_RETRY_SECS)

    @private
    async def nvme_connect_on_node(self, jbof_ip, localnode):
        if localnode:
            await self.middleware.call("jbof.nvme_connect", jbof_ip)
        else:
            try:
                await self.middleware.call("failover.call_remote", "jbof.nvme_connect", [jbof_ip])
            except CallError as e:
                if e.errno != CallError.ENOMETHOD:
                    raise

    @private
    def nvme_connect(self, ip, nr_io_queues=16):
        command = ["nvme", "connect-all", "-t", "rdma", "-a", ip, "--persistent", "-i", f"{nr_io_queues}"]
        ret = subprocess.run(command, capture_output=True)
        if ret.returncode:
            error = ret.stderr.decode() if ret.stderr else ret.stdout.decode()
            if not error:
                error = "No error message reported"
            self.logger.debug("Failed to execute command: %r with error: %r", " ".join(command), error)
            raise CallError(f"Failed connect NVMe disks: {error}")
        return True

    @private
    def nvme_disconnect(self, ips):
        """Iterate through all nvme devices that have a transport protocol
        of RDMA and disconnect from this host"""
        nqns = []
        for nvme, info in get_sys_class_nvme().items():
            if info["transport_protocol"] == "rdma" and any(ip == info["transport_address"] for ip in ips):
                nqns.append(info["subsysnqn"])

        len_nqns = len(nqns)
        if len_nqns > 0:
            self.logger.debug("Disconnecting %r NQNs", len_nqns)
            command = ["nvme", "disconnect", "-n", ",".join(nqns)]
            ret = subprocess.run(command, capture_output=True)
            if ret.returncode:
                error = ret.stderr.decode() if ret.stderr else ret.stdout.decode()
                if not error:
                    error = "No error message reported"
                raise CallError(f"Failed disconnect NVMe disks: {error}")

    @private
    async def unwire_host(self, jbof):
        """Unware the dataplane interfaces of the specified JBOF."""
        possible_host_ips = []
        possible_shelf_ips = []
        # Really only expect 4 interfaces, but the shelf may not answer. So over-estimate, as we check them anyway.
        for eth_index in range(6):
            possible_host_ips.append(initiator_static_ip(jbof["index"], eth_index))
            possible_shelf_ips.append(jbof_static_ip(jbof["index"], eth_index))

        # Disconnect NVMe disks
        try:
            if await self.middleware.call("failover.licensed"):
                # HA system
                try:
                    await asyncio.gather(
                        self.middleware.call("jbof.nvme_disconnect", possible_shelf_ips),
                        self.middleware.call("failover.call_remote", "jbof.nvme_disconnect", [possible_shelf_ips]),
                    )
                except CallError as e:
                    if e.errno != CallError.ENOMETHOD:
                        raise
                    # If other controller is not updated to include this method then nothing to tear down
            else:
                await self.middleware.call("jbof.nvme_disconnect", possible_shelf_ips)
        except Exception:
            # Log the exception, but continue to cleanup RDMA interfaces
            self.logger.error("Failed to disconnect NVMe disks", exc_info=True)

        # Disconnect interfaces
        for interface in await self.middleware.call("rdma.interface.query", [["address", "in", possible_host_ips]]):
            await self.middleware.call("rdma.interface.delete", interface["id"])

    @private
    async def unwire_dataplane(self, jbof):
        """Unware the dataplane interfaces of the specified JBOF."""
        await self.middleware.call("jbof.unwire_host", jbof)
        await self.middleware.call("jbof.unwire_shelf", jbof)

    @private
    async def configure(self):
        interfaces = await self.middleware.call("rdma.interface.configure")

        for interface in interfaces:
            jbof_ip = jbof_static_ip_from_initiator_ip(interface["address"])
            await self.middleware.call("jbof.nvme_connect", jbof_ip)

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
        interfaces = await self.middleware.call(
            "rdma.interface.query", [["address", "in", possible_host_ips], ["node", "=", node]]
        )
        for interface in interfaces:
            await self.middleware.call(
                "rdma.interface.local_configure_interface",
                interface["ifname"],
                interface["address"],
                interface["prefixlen"],
                interface["mtu"],
            )
            jbof_ips.append(jbof_static_ip_from_initiator_ip(interface["address"]))
            self.logger.debug(f"Configured {interface['address']} for NVMe/RoCE")

        # Next do the NVMe connect
        # Include some retry code, but expect it won't get used.
        retries = 5
        while retries:
            retries -= 1
            # Note that we iterate over a COPY of jbof_ips so that we can remove items
            for jbof_ip in jbof_ips[:]:
                try:
                    await self.middleware.call("jbof.nvme_connect", jbof_ip)
                    jbof_ips.remove(jbof_ip)
                    self.logger.debug(f"Connected NVMe/RoCE: {jbof_ip}")
                except CallError:
                    if retries:
                        self.logger.info(f"Failed to connect to {jbof_ip}, will retry")
                        await asyncio.sleep(1)
                    else:
                        raise
            if not jbof_ips:
                return

    @private
    def load_modules(self):
        if not os.path.exists("/dev/nvme-fabrics"):
            subprocess.run(["modprobe", "nvme_rdma"])

    @private
    @job(lock="configure_job")
    async def configure_job(self, job, reload_fenced=False):
        """Bring up any previously configured JBOF NVMe/RoCE configuration.

        Each JBOF will be brought up in parallel.

        Result will be a dict with keys 'failed' (boolean) and 'message' (str).
        """
        job.set_progress(0, "Configure RDMA interfaces")
        failed = False

        if await self.middleware.call("failover.licensed"):
            node = await self.middleware.call("failover.node")
        else:
            node = ""

        jbofs = await self.middleware.call("jbof.query")
        if not jbofs:
            err = "No JBOFs need to be configured"
            job.set_progress(100, err)
            return {"failed": failed, "message": err}

        # Just in case this hasn't already been loaded.
        await self.middleware.call("jbof.load_modules")

        # Bring up the JBOFs in parallel.
        exceptions = await asyncio.gather(
            *[self.configure_jbof(node, jbof["index"]) for jbof in jbofs], return_exceptions=True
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
            err = f"Failure connecting {fail_count} JBOFs: {', '.join(failures)}"
            self.logger.error(err)
            job.set_progress(percent, err)
            failed = True
        else:
            percent = percent_available
            err = "Completed boot-time bring up of NVMe/RoCE"
            job.set_progress(percent, err)

        # Reload fenced if requested
        if reload_fenced and (await self.middleware.call("failover.fenced.run_info"))["running"]:
            try:
                await self.middleware.call("failover.fenced.signal", {"reload": True})
                self.logger.debug("Reloaded fenced")
                job.set_progress(percent + 10, err + ", reloaded fenced")
            except Exception:
                self.logger.error("Unhandled exception reloading fenced", exc_info=True)
                job.set_progress(percent, err + ", failed to reload fenced")
                failed = True
        else:
            job.set_progress(percent + 10, err)

        # This gets returned as the job.result
        return {"failed": failed, "message": err}
