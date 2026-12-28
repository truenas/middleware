<%
import ipaddress

from middlewared.api.current import SyslogServer
from middlewared.logger import DEFAULT_SYSLOG_PATH, NGINX_LOG_PATH, ALL_LOG_FILES, AUDIT_HANDLER_LOGFILE

logger = middleware.logger

# The messages coming in via middleware are already formatted by logger
# and so we don't want to do additional formatting.
syslog_template = 'template("${MESSAGE}\\n")'


def generate_syslog_remote_destination(server: SyslogServer, d_name: str) -> str:
    address = server.host
    transport = server.transport.lower()

    if "]:" in address or (":" in address and not "]" in address): 
        host, port = address.rsplit(":", 1)
    elif transport == "tls":
        host, port = address, "6514"
    else:
        host, port = address, "514"

    host = host.replace("[", "").replace("]", "")
    cert_id = server.tls_certificate

    remotelog_stanza = (
     f'destination {d_name} {{\n'
      '  syslog(\n'
     f'    "{host}"\n'
     f'    port({port})\n'
      '    ip-protocol(6)\n'
     f'    transport({transport})\n'
    )

    if transport == "tls":
        # Both mutual and one-way TLS require this
        remotelog_stanza += '    tls(\n'
        remotelog_stanza += '      ca-file("/etc/ssl/certs/ca-certificates.crt")\n'

        # Send the server name (SNI) so a TLS proxy that routes by name can forward the connection.
        # syslog-ng sends the host exactly as configured, and SNI must not carry an IP address
        # (RFC 6066), so only send it for host names.
        try:
            ipaddress.ip_address(host)
        except ValueError:
            remotelog_stanza += '      sni(yes)\n'

        if cert_id is not None:
            # Mutual TLS
            certificate = middleware.call_sync2(
                middleware.services.certificate.query,
                [["id", "=", cert_id]],
            )
            if certificate:
                remotelog_stanza += f'      key-file(\"{certificate[0].privatekey_path}\")\n'
                remotelog_stanza += f'      cert-file(\"{certificate[0].certificate_path}\")\n'
        remotelog_stanza += '    )\n'

    remotelog_stanza += (
      '  );\n'  # end syslog
      '};\n\n'  # end destination

     f'log {{ source(s_tn_middleware); filter(f_tnremote); destination({d_name}); }};\n'
     f'log {{ source(s_tn_auditd); filter(f_tnremote); destination({d_name}); }};\n'
     f'log {{ source(s_src); filter(f_tnremote); destination({d_name}); }};\n'
     f'log {{ source(s_nginx_logs); filter(f_tnremote); destination({d_name}); }};\n'
    )

    return remotelog_stanza
%>\
@version: current
@include "scl.conf"

##################
# GLOBAL options
##################
options {
  chain_hostnames(off);
  flush_lines(0);
  use_dns(no);
  use_fqdn(${'yes' if render_ctx['system.advanced.config'].fqdn_syslog else 'no'});
  dns_cache(no);
  owner("root");
  group("adm");
  perm(0640);
  stats(freq(0));
  bad_hostname("^gconfd$");
};

##################
# DEFAULT SOURCES
##################
source s_src { system(); internal(); };

source s_tn_middleware {
  unix-stream("${DEFAULT_SYSLOG_PATH}" create-dirs(yes) perm(0600));
};

source s_tn_auditd {
  unix-stream("/var/run/syslog-ng/auditd.sock" create-dirs(yes) perm(0600));
};

##################
# filters
##################
@include "/etc/syslog-ng/conf.d/tnfilters.conf"

##################
# destinations
##################
@include "/etc/syslog-ng/conf.d/tndestinations.conf"

## Remote syslog stanza needs to be here _before_ the audit-related configuration
% if render_ctx['system.advanced.config'].syslogservers:
##################
# remote logging
##################
source s_nginx_logs {
  wildcard-file(
    base-dir("${NGINX_LOG_PATH}")
    filename-pattern("access.log")
  );
  wildcard-file(
    base-dir("${NGINX_LOG_PATH}")
    filename-pattern("error.log")
  );
};

% for i, server in enumerate(render_ctx['system.advanced.config'].syslogservers):
${generate_syslog_remote_destination(server, 'loghost' + str(i))}
% endfor
% endif
##################
# audit-related configuration
##################
@include "/etc/syslog-ng/conf.d/tnaudit.conf"

#######################
# Log paths
########################
log {
  source(s_src);
  filter(f_scst);
  destination { file("/var/log/scst.log"); };
  flags(final);
};

log {
  source(s_src);
  filter(f_discovery);
  destination { file("/var/log/truenas-discoveryd.log"); };
  flags(final);
};

log {
  source(s_src);
  filter(f_truenas_s3);
  destination { file("/var/log/truenas_s3.log"); };
  flags(final);
};

log {
  source(s_src);
  filter(f_truenas_smbhad);
  destination { file("/var/log/truenas_smbhad.log"); };
  flags(final);
};

log {
  source(s_src);
  filter(f_truesearch);
  destination { file("/var/log/truesearchd.log"); };
  flags(final);
};

#######################
# Middlewared-related log files
########################
% for tnlog in ALL_LOG_FILES:
% if tnlog.name != 'audit_handler':
log {
  source(s_tn_middleware); filter(f_${tnlog.name or "middleware"});
  destination { file(${tnlog.logfile} ${syslog_template}); };
};
% endif
% endfor

# Audit handler logs from journal (via /dev/log)
# This captures audit_handler messages that log to journald instead of middleware.sock
# Note: audit_handler is excluded from the s_tn_middleware loop above to avoid duplicate destinations
log {
  source(s_src); filter(f_audit_handler);
  destination { file("${AUDIT_HANDLER_LOGFILE}" ${syslog_template}); };
};

log { source(s_src); filter(f_auth); destination(d_auth); };
log { source(s_src); filter(f_cron); destination(d_cron); };
log { source(s_src); filter(f_daemon); destination(d_daemon); };
log { source(s_src); filter(f_kern); destination(d_kern); };
log { source(s_src); filter(f_syslog3); destination(d_syslog); };
log { source(s_src); filter(f_user); destination(d_user); };
log { source(s_src); filter(f_uucp); destination(d_uucp); };
log { source(s_src); filter(f_mail); destination(d_mail); };
log { source(s_src); filter(f_debug); destination(d_debug); };
log { source(s_src); filter(f_error); destination(d_error); };
log { source(s_src); filter(f_messages); destination(d_messages); };
log { source(s_src); filter(f_console); destination(d_console_all); destination(d_xconsole); };
log { source(s_src); filter(f_crit); destination(d_console); };
