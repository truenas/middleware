<%
    import random
    import shlex

    from middlewared.api.base import dump

    system_advanced = middleware.call_sync2(middleware.services.system.advanced.config)
    resilver = middleware.call_sync2(middleware.services.pool.resilver.config)
    boot_pool = middleware.call_sync2(middleware.services.boot.pool_name)
%>\
SHELL=/bin/sh
PATH=/etc:/bin:/sbin:/usr/bin:/usr/sbin:/usr/local/bin:/usr/local/sbin

30 3 * * * root midclt call directoryservices.cache_refresh > /dev/null 2>&1
45 3 * * * root midclt call config.backup >/dev/null 2>&1

45 3 * * * root midclt call pool.scrub.run ${boot_pool} ${system_advanced.boot_scrub} > /dev/null 2>&1

## Don't run these on TrueNAS HA standby controllers
## Redmine 55908
% if middleware.call_sync("failover.status") != "BACKUP":
    % for cron_job in middleware.call_sync2(middleware.services.cronjob.query, [["enabled", "=", True]]):
${' '.join(middleware.call_sync2(middleware.services.cronjob.construct_cron_command, cron_job.schedule, "root", f"midclt call cronjob.run {cron_job.id} true"))}
    % endfor

    % for rsync_task in middleware.call_sync2(middleware.services.rsynctask.query, [["enabled", "=", True]]):
<%
    if rsync_task.locked:
        middleware.call_sync2(middleware.services.rsynctask.generate_locked_alert, rsync_task.id)
        continue
    else:
        middleware.call_sync2(middleware.services.rsynctask.remove_locked_alert, rsync_task.id)
%>\
${' '.join(middleware.call_sync2(middleware.services.cronjob.construct_cron_command, dump(rsync_task.schedule), "root", f"midclt call rsynctask.run {rsync_task.id}"))}
    % endfor

    % for cloud_sync_task in middleware.call_sync2(middleware.services.cloudsync.query, [["enabled", "=", True]]):
<%
    if cloud_sync_task.locked:
        middleware.call_sync2(middleware.services.cloudsync.generate_locked_alert, cloud_sync_task.id)
        continue
    else:
        middleware.call_sync2(middleware.services.cloudsync.remove_locked_alert, cloud_sync_task.id)
%>\
${' '.join(middleware.call_sync2(middleware.services.cronjob.construct_cron_command, dump(cloud_sync_task.schedule), "root", f"midclt call cloudsync.sync {cloud_sync_task.id}"))}
    % endfor

    % for cloud_backup_task in middleware.call_sync2(middleware.services.cloud_backup.query, [["enabled", "=", True]]):
<%
    if cloud_backup_task.locked:
        middleware.call_sync2(middleware.services.cloud_backup.generate_locked_alert, cloud_backup_task.id)
        continue
    else:
        middleware.call_sync2(middleware.services.cloud_backup.remove_locked_alert, cloud_backup_task.id)
%>\
${' '.join(middleware.call_sync2(middleware.services.cronjob.construct_cron_command, dump(cloud_backup_task.schedule), "root", f"midclt call cloud_backup.sync {cloud_backup_task.id}"))}
    % endfor

    % for job in middleware.call_sync("pool.scrub.query", [["enabled", "=", True]]):
${' '.join(middleware.call_sync2(middleware.services.cronjob.construct_cron_command, job["schedule"], "root", f"midclt call pool.scrub.run {shlex.quote(job['pool_name'])} {job['threshold']}"))}
    % endfor

    % if resilver.enabled:
${resilver.begin.split(":")[1]} ${resilver.begin.split(":")[0]} * * * root \
        midclt call pool.resilver.configure_priority > /dev/null 2>&1

${resilver.end.split(":")[1]} ${resilver.end.split(":")[0]} * * * root \
        midclt call pool.resilver.configure_priority > /dev/null 2>&1
    % endif

## Use `config_internal` since `update.config` will fail if there is no internet connection
    % if middleware.call_sync2(middleware.services.update.config_safe).autocheck:
${random.randint(0, 59)} \
${random.randint(1, 4)} \
* * * root midclt call update.download > /dev/null 2>&1
    % endif

% endif
