# Copyright (c) - iXsystems Inc. dba TrueNAS
#
# Licensed under the terms of the TrueNAS Enterprise License Agreement
# See the file LICENSE.IX for complete terms and conditions

from subprocess import PIPE, STDOUT, run

from middlewared.service import CallError, Service, job

FW_RULES_FILE = '/tmp/fw-rules.nft'
JOB_LOCK = 'firewall_rules_update'


class NftablesService(Service):

    class Config:
        namespace = 'failover.firewall'
        private = True

    def generate_rules(self, data):
        """Generate a list of v4 and v6 firewall rules and apply them to nftables"""
        if data['drop']:
            sshport = self.middleware.call_sync2(self.middleware.services.ssh.config).tcpport
            web = self.middleware.call_sync2(self.middleware.services.system.general.config)

        for i in ('ip', 'ip6'):
            rules = [
                f'add table {i} filter',
                f'add chain {i} filter INPUT {{ type filter hook input priority 0; policy accept; }}',
                f'add chain {i} filter FORWARD {{ type filter hook forward priority 0; policy accept; }}',
                f'add chain {i} filter OUTPUT {{ type filter hook output priority 0; policy accept; }}',
            ]
            if data['drop']:
                # we always allow ssh and webUI access when limiting inbound connections
                rules.append(f'add rule {i} filter INPUT tcp dport {sshport} counter accept')
                rules.append(f'add rule {i} filter INPUT tcp dport {web.ui_port} counter accept')
                rules.append(f'add rule {i} filter INPUT tcp dport {web.ui_httpsport} counter accept')
                if data['replies']:
                    # allow their replies too
                    rules.append(f'add rule {i} filter OUTPUT tcp sport {sshport} counter accept')
                    rules.append(f'add rule {i} filter OUTPUT tcp sport {web.ui_port} counter accept')
                    rules.append(f'add rule {i} filter OUTPUT tcp sport {web.ui_httpsport} counter accept')
                    # block SMB on all addresses, not just the VIPs
                    rules.append(f'add rule {i} filter INPUT tcp dport {{ 139, 445 }} counter drop')
                    rules.append(f'add rule {i} filter OUTPUT tcp sport {{ 139, 445 }} counter drop')
                # only tcp and udp are dropped so that icmp (ping, path MTU
                # discovery, IPv6 neighbor discovery) keeps working on the VIPs
                drop = 'meta l4proto { tcp, udp } counter drop'
                for j in data['vips']:
                    # only block the VIPs because there is the possibility of
                    # running MPIO for iSCSI which uses the non-VIP addresses of
                    # each controller on an HA system. We, obviously, dont want
                    # to block traffic there.
                    if j['type'] == 'INET' and i == 'ip':
                        rules.append(f'add rule {i} filter INPUT {i} daddr {j["address"]}/32 {drop}')
                        if data['replies']:
                            rules.append(f'add rule {i} filter OUTPUT {i} saddr {j["address"]}/32 {drop}')
                    elif j['type'] == 'INET6' and i == 'ip6':
                        rules.append(f'add rule {i} filter INPUT {i} daddr {j["address"]}/128 {drop}')
                        if data['replies']:
                            rules.append(f'add rule {i} filter OUTPUT {i} saddr {j["address"]}/128 {drop}')

            if i == 'ip':
                v4 = rules
            else:
                v6 = rules

        # now we write the rulesets to a file
        try:
            with open(FW_RULES_FILE, 'w+') as f:
                f.write('\n'.join(v4 + v6))  # combine the rules into a single ruleset
        except Exception as e:
            raise CallError(f'Failed writing {FW_RULES_FILE!r} with error {e}')

        # finally, we load the rulesets into nftables
        # note: this is an atomic operation (-f) so we don't need to worry about obscure race conditions
        rv = run(['nft', '-f', FW_RULES_FILE], stdout=PIPE, stderr=STDOUT)
        if rv.returncode:
            raise CallError(f'Failed restoring firewall rules: {rv.stdout}')

        return True

    def flush_chains(self):
        flushed = True
        for i in ('ip', 'ip6'):
            for chain in ('INPUT', 'OUTPUT'):
                cp = run(['nft', 'flush', 'chain', i, 'filter', chain], stdout=PIPE, stderr=STDOUT)
                flushed &= not bool(cp.returncode)
        return flushed

    @job(lock=JOB_LOCK)
    def drop_all(self, job, replies=False):
        """
        Drops (silently) all v4/v6 inbound TCP/UDP traffic destined for
        the VIP addresses on a TrueNAS SCALE HA system. SSH and webUI
        mgmt traffic is always allowed.

        With `replies`, also drops outbound VIP traffic, and SMB traffic both
        ways on all addresses. Use it only right before this controller is
        reset (see failover.prepare_failover).

        NOTE:
            Do not call this unless you know what
            you're doing or you can cause a service
            disruption.
        """
        if not self.middleware.call_sync('failover.licensed'):
            return False

        vips = []
        for i in self.middleware.call_sync('interface.query'):
            for j in i.get('failover_virtual_aliases', []):
                vips.append(j)
        if not vips:
            raise CallError('No VIP addresses detected on system')

        if not self.flush_chains():
            self.logger.error('Failed flushing INPUT and OUTPUT chains')

        return self.generate_rules({'drop': True, 'replies': replies, 'vips': vips})

    @job(lock=JOB_LOCK)
    def accept_all(self, job):
        """Accepts all v4/v6 inbound traffic"""
        if not self.middleware.call_sync('failover.licensed'):
            return False

        if not self.flush_chains():
            self.logger.error('Failed flushing INPUT and OUTPUT chains')

        self.generate_rules({'drop': False, 'replies': False, 'vips': []})

        # Host lookups can fail while the VIPs are blocked. nscd keeps those failures for up to 30 seconds,
        # so directory services would fail to find the domain controllers after the traffic is allowed.
        cp = run(['nscd', '-i', 'hosts'], stdout=PIPE, stderr=STDOUT)
        if cp.returncode:
            self.logger.warning('Failed to invalidate the nscd hosts cache: %s', cp.stdout.decode().strip())

        return True
