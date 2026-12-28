import pytest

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


@ha_test
@pytest.mark.parametrize("replies", [False, True])
def test_drop_all_blocks_the_vips(replies):
    vips = [
        ("ip" if alias["type"] == "INET" else "ip6", alias["address"])
        for interface in call("interface.query")
        for alias in interface["failover_virtual_aliases"]
    ]
    assert vips

    # SSH and the web UI stay available, so the test can continue on the VIP.
    call("failover.firewall.drop_all", replies, job=True)
    try:
        rules = ssh("nft list ruleset").splitlines()
    finally:
        call("failover.firewall.accept_all", job=True)
    rules_after = ssh("nft list ruleset").splitlines()

    def dropped(rules, match):
        return any(f"{match} " in rule and rule.endswith("drop") for rule in rules)

    for family, address in vips:
        assert dropped(rules, f"{family} daddr {address}")
        assert dropped(rules, f"{family} saddr {address}") is replies
        assert not dropped(rules_after, f"{family} daddr {address}")
        assert not dropped(rules_after, f"{family} saddr {address}")
