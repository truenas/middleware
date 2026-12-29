<%
    import ipaddress
    import socket
    from collections.abc import Sequence
    from pathlib import Path
    from middlewared.alert.source.nfs_host import NFSHostnameLookupFailAlert
    from middlewared.alert.source.nfs_exportsd import NFSexportMappingInvalidNamesAlert
    from middlewared.api.current import GroupGetGroupObj, NFSEntry, SharingNFSEntry, UserGetUserObj
    from middlewared.plugins.nfs_.utils import leftmost_has_wildcards, path_exportable

    def do_map(share: SharingNFSEntry, map_type: str, map_ids: dict[str, int | str], alert_shares: dict[str, list[str]]) -> list[str]:
        output = []
        invalid_name = []

        if usrname := getattr(share, f'{map_type}_user'):
            try:
                uid = middleware.call_sync2(
                    middleware.services.user.get_user_obj, UserGetUserObj(username=usrname),
                ).pw_uid
                map_ids[f'{map_type}_user'] = uid
                output.append(f'anonuid={uid}')
            except KeyError:
                # report the invalid name
                map_ids[f'{map_type}_user'] = usrname
                invalid_name.append(usrname)

        if grpname := getattr(share, f'{map_type}_group'):
            try:
                gid = middleware.call_sync2(
                    middleware.services.group.get_group_obj, GroupGetGroupObj(groupname=grpname),
                ).gr_gid
                map_ids[f'{map_type}_group'] = gid
                output.append(f'anongid={gid}')
            except KeyError:
                # report the invalid name
                map_ids[f'{map_type}_group'] = grpname
                invalid_name.append(grpname)

        if invalid_name:
            try:
                alert_shares[share.path] += invalid_name
            except KeyError:
                alert_shares[share.path] = invalid_name
            # Raise KeyError For alert reporting and skip this share
            raise KeyError(f'Missing {invalid_name}') from None

        return output


    def generate_options(share: SharingNFSEntry, global_sec: Sequence[str], config: NFSEntry, alert_shares: dict[str, list[str]]) -> str:
        params = []
        mapall = []
        maproot = []
        map_ids: dict[str, int | str] = {
            'maproot_user': -1,
            'maproot_group': -1,
            'mapall_user': -1,
            'mapall_group': -1,
        }

        if share.security:
            sec = f'sec={":".join(share.security)}'
            params.append(sec.lower())
        else:
            sec = f'sec={":".join(global_sec)}'
            params.append(sec)

        if not share.ro:
            params.append("rw")

        # report and scrub out shares with invalid names
        mapall = do_map(share, "mapall", map_ids, alert_shares)

        if mapall:
            params.extend(mapall)
            params.append("all_squash")

        maproot = do_map(share, "maproot", map_ids, alert_shares)
        if map_ids['maproot_user'] == 0 and map_ids['maproot_group'] == 0:
            params.append('no_root_squash')
            maproot = []

        if maproot:
            params.extend(maproot)

        if config.allow_nonroot:
            params.append("insecure")

        return ','.join(params)

    def parse_host(hostname: str, gaierrors: list[str]) -> str | None:
        if hostname.startswith('@'):
            # This is a netgroup, skip validation
            return hostname

        if leftmost_has_wildcards(hostname):
            # This is a wildcarded name, skip validation
            return hostname

        try:
            addr = ipaddress.ip_address(hostname)
            return addr.compressed

        except ValueError:
            pass

        try:
            socket.getaddrinfo(hostname, None)
        except socket.gaierror:
            gaierrors.append(hostname)
            return None

        return hostname

    entries = []
    gaierrors: list[str] = []
    alert_shares: dict[str, list[str]] = {}

    config = render_ctx["nfs.config"]
    shares = render_ctx["sharing.nfs.query"]

    has_nfs_principal = middleware.call_sync('kerberos.keytab.has_nfs_principal')
    global_sec = middleware.call_sync2(middleware.services.nfs.sec, config, has_nfs_principal) or ["sys"]

    for share in shares:
        if share.locked:
            middleware.logger.debug(
                'Skipping generation of share %r as the underlying resource is locked', share.path
            )
            middleware.call_sync2(middleware.services.sharing.nfs.generate_locked_alert, share.id)
            continue

        # The unlock at boot does not handle attachments, so it leaves the alert in place.
        middleware.call_sync2(middleware.services.sharing.nfs.remove_locked_alert, share.id)

        if not path_exportable(share.path):
            middleware.logger.warning(
                '%r: omitting from NFS exports, as exports(5) cannot carry a double quote, backslash or control '
                'character in a path', share.path
            )
            continue

        p = Path(share.path)
        if not p.exists():
            middleware.logger.info("%s: path does not exist, omitting from NFS exports", p)
            continue

        try:
            params = generate_options(share, global_sec, config, alert_shares)
        except KeyError:
            middleware.logger.info("%s: error in share options, omitting from NFS exports", p)
            continue

        anonymous = True
        options = []
        params += ",no_subtree_check" if p.is_mount() else ",subtree_check"

        if share.expose_snapshots:
            params += ",zfs_snapdir"

        for host in share.hosts:
            anonymous = False
            export_host = parse_host(host, gaierrors)
            if export_host is None:
                continue

            options.append(f'{host}({params})')

        for network in share.networks:
            options.append(f'{network}({params})')
            anonymous = False

        if anonymous:
            options.append(f'*({params})')

        if not options:
            # this may happen if no hosts resolve
            continue

        entries.append({"path": share.path, "options": options})

    if gaierrors:
        middleware.call_sync2(
            middleware.services.alert.oneshot_create,
            NFSHostnameLookupFailAlert(hosts=', '.join(gaierrors))
        )
    else:
        middleware.call_sync2(middleware.services.alert.oneshot_delete, 'NFSHostnameLookupFail', None)

    if alert_shares:
        disabled_shares = []
        for sharepath, invalid_names in alert_shares.items():
            names = ','.join(invalid_names)
            middleware.logger.warning('%s: Disabling this NFS share. Mapping invalid names: %s', sharepath, names)
            disabled_shares.append(f'({sharepath}: {names})')

        middleware.call_sync2(
            middleware.services.alert.oneshot_create,
            NFSexportMappingInvalidNamesAlert(share_list=','.join(disabled_shares))
        )
    else:
        middleware.call_sync2(middleware.services.alert.oneshot_delete, "NFSexportMappingInvalidNames")


%>
% for export in entries:
"${export["path"]}"${"\\\n\t"}${"\\\n\t".join(export["options"])}
% endfor
