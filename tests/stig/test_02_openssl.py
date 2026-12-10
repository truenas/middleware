import pytest
import time

from middlewared.test.integration.utils import call, ha_test, ssh


retry = 5
# Must match FIPS_VERSION in https://github.com/truenas/openssl-fips (debian/rules)
fips_version = "3.5.9"


def openssl_providers(output):
    """Parse `openssl list -providers` output into {provider: {attribute: value}}."""
    providers = {}
    current = None
    for line in output.splitlines():
        if not line.strip() or line.strip() == "Providers:":
            continue
        if line.startswith("    ") and current is not None:
            key, _, value = line.strip().partition(":")
            current[key] = value.strip()
        else:
            current = providers.setdefault(line.strip(), {})
    return providers


@pytest.mark.timeout(1200)
@ha_test
def test_fips_version():
    # First check that HA is in good state
    for i in range(10):
        if call('failover.disabled.reasons') == []:
            break
        time.sleep(5)

    # The reason we have a set of commands in a payload is because of some annoying FIPS technicalities.
    # Basically, when FIPS is enabled, we can't use SSH because the SSH key used by root isn't using a FIPS provided algorithm. (this might need to be investigated further)
    # To allow testing, we write our FIPS information to a file during this phase, and then go disable FIPS to get SSH back all in one joint command.
    payload = """midclt call --job system.security.update '{"enable_fips": true}' && openssl list -providers > /root/osslproviders && midclt call system.reboot.info > /root/osslreboot && sleep 60 && midclt call --job system.security.update '{"enable_fips": false}'"""

    ssh(payload, complete_response=True, timeout=500)

    # Check that things are what we expect when FIPS was enabled
    fips = openssl_providers(ssh("cat /root/osslproviders")).get("fips")
    assert fips is not None, "FIPS provider is not loaded while FIPS is enabled"
    assert fips["name"] == "OpenSSL FIPS Provider"
    assert fips["version"] == fips_version
    assert fips["status"] == "active"
    assert "FIPS configuration was changed." in ssh("cat /root/osslreboot")

    # Check that we no longer have FIPS enabled. Look for the provider itself rather than its version string:
    # the default provider reports the system OpenSSL version, which can be the same as the FIPS provider's.
    assert "fips" not in openssl_providers(ssh("openssl list -providers"))
    assert call("system.reboot.info")["reboot_required_reasons"] == []
