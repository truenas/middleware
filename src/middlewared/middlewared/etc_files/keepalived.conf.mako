<%
    from typing import NotRequired, TypedDict

    from middlewared.api.current import InterfaceEntryAlias

    licensed = middleware.call_sync('failover.licensed')
    node = middleware.call_sync('failover.node')

    if licensed and node == 'MANUAL':
        middleware.logger.error(
            'Chassis position could not be determined.'
            ' Keepalived config not generated.'
        )
        raise FileShouldNotExist()
    elif not licensed:
        return ''

    prio = middleware.call_sync('failover.vrrp.get_priority')
    config = middleware.call_sync('failover.config')

    advert_int = .68 # default 2 second timeout
    if config['timeout'] > 2:
        # https://tools.ietf.org/html/rfc5798#section-6.1
        # Formula is there so I solved for (y) to get advert_int
        # I round to the 100th decimal place since VRRP version 3
        # uses centisecond intervals by default
        advert_int = round(((128 * config['timeout']) / 385), 2)
        if advert_int > 40.95:
            # VRRPv3 carries the advertisement interval in a 12-bit
            # centisecond field, so keepalived rejects anything above
            # 40.95 seconds and fails to apply the config entirely
            middleware.logger.warning(
                'failover.timeout: %r produces a VRRP advertisement interval of %.2f seconds'
                ' which exceeds the VRRPv3 maximum, clamping to 40.95 seconds',
                config['timeout'], advert_int,
            )
            advert_int = 40.95

    info = [i for i in middleware.call_sync2(middleware.services.interface.query) if len(i.failover_virtual_aliases)]
    if not info:
        middleware.logger.error(
            'No interfaces configured for failover.'
            ' Keepalived config not generated.'
        )
        raise FileShouldNotExist()

    # keepalived requires that ipv4 and ipv6 addresses for a given
    # interface be separated into their own vrrp_instance entry
    class VrrpInstance(TypedDict):
        name: str
        aliases: list[InterfaceEntryAlias]
        failover_aliases: list[InterfaceEntryAlias]
        failover_virtual_aliases: list[InterfaceEntryAlias]
        unicast_src_ip: NotRequired[str]

    ips: list[VrrpInstance] = []
    both_ip_versions = []
    for iface in info:
        ips.append({
            'name': iface.id + '_v4',
            'aliases': [j for j in iface.aliases if j.type == 'INET'],
            'failover_aliases': [j for j in iface.failover_aliases if j.type == 'INET'],
            'failover_virtual_aliases': [j for j in iface.failover_virtual_aliases if j.type == 'INET'],
        })
        ips.append({
            'name': iface.id + '_v6',
            'aliases': [j for j in iface.aliases if j.type == 'INET6'],
            'failover_aliases': [j for j in iface.failover_aliases if j.type == 'INET6'],
            'failover_virtual_aliases': [j for j in iface.failover_virtual_aliases if j.type == 'INET6'],
        })
        if ips[-1]['aliases'] and ips[-2]['aliases']:
            both_ip_versions.append(iface.id)

    # ipv4 or ipv6 addresses might not exist so remove them from
    # here so we don't generate an empty entry in the config
    ips = [i for i in ips if i['aliases']]

    # keepalived binds the unicast receive socket to the advert source address.
    # Without unicast_src_ip it uses the first address it learns on the interface
    # (the link-local for IPv6) while the peer sends to our configured address,
    # so adverts are never received and both nodes become MASTER. Use the
    # address the peer is configured to send to.
    for vrrp in ips:
        if node == 'A':
            vrrp['unicast_src_ip'] = vrrp['aliases'][0].address
        else:
            vrrp['unicast_src_ip'] = vrrp['failover_aliases'][0].address

%>\
global_defs {
    vrrp_notify_fifo /var/run/vrrpd.fifo
}
% for iface_id in both_ip_versions:
vrrp_sync_group ${iface_id} {
    group {
        ${iface_id}_v4
        ${iface_id}_v6
    }
}
% endfor
% for vrrp in ips:
vrrp_instance ${vrrp['name']} {
    interface ${vrrp['name'].split('_')[0]}
    state BACKUP
    advert_int ${advert_int}
    preempt
    virtual_router_id 20
    priority ${prio}
    version 3
    unicast_src_ip ${vrrp['unicast_src_ip']}
    unicast_peer {
    % for j in vrrp['failover_aliases'] if node == 'A' else vrrp['aliases']:
        ${j.address}
    % endfor
    }
    virtual_ipaddress {
    % for j in vrrp['failover_virtual_aliases']:
        ${j.address}
    % endfor
    }
}
% endfor
