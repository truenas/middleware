from middlewared.test.integration.utils import call, ha_test, ssh


@ha_test
def test_accept_all_invalidates_nscd_hosts_cache():
    def cached_hosts():
        hosts_stats = ssh("nscd -g").split("hosts cache:")[1].splitlines()
        return int(next(line for line in hosts_stats if "current number of cached values" in line).split()[0])

    # These lookups resolve from /etc/hosts, so they need no DNS. nscd keeps them as four entries for an hour.
    ssh("getent hosts localhost; getent ahosts localhost; getent hosts 127.0.0.1; getent hosts ::1")
    assert cached_hosts() >= 4

    call("failover.firewall.accept_all", job=True)

    assert cached_hosts() < 4
