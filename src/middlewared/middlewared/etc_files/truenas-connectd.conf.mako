<%
    data = render_ctx["tn_connect.connectd_render_data"]
    if data is None:
        raise FileShouldNotExist()
%>\
# Written by middleware from the TrueNAS Connect configuration. Changes made here are lost.
[connectd]
signaling_url = ${data.signaling_url}
registration_credential = ${data.registration_credential}
bridge_url = ${data.bridge_url}
turn_hosts = ${", ".join(data.turn_hosts)}
