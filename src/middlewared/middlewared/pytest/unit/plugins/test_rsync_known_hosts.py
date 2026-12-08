import pytest

from middlewared.plugins.rsync.validate import host_key_is_known

KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIIzWsp5PyPRsIwR/gtU3s5840B8Au2MfD+nskDoFeikW"
# Written by `ssh-keygen -H` for `localhost` and `[localhost]:10022`
HASHED_22 = f"|1|uy2bsNBUb+iT3wO0FqczqjA0hC8=|WxB18dvT/GIMrUQPaXXs9XPxdak= {KEY}"
HASHED_10022 = f"|1|HBbWyMZ8X8e+KXIX49FBi2Zk8d4=|CJY8Azc0LqPGwALUflSyC4XjmqM= {KEY}"


@pytest.mark.parametrize(
    "known_hosts,host,port,known",
    [
        (f"localhost {KEY}\n", "localhost", 22, True),
        (f"localhost {KEY}\n", "LocalHost", 22, True),
        (f"localhost {KEY}\n", "localhost", 10022, True),
        (f"[localhost]:10022 {KEY}\n", "localhost", 10022, True),
        (f"[localhost]:10022 {KEY}\n", "localhost", 22, False),
        (f"other,::1 {KEY}", "::1", 22, True),
        (f"*.example.com {KEY}", "nas.example.com", 22, True),
        (f"nas?.example.com {KEY}", "nas1.example.com", 22, True),
        (f"!bad.example.com,*.example.com {KEY}", "bad.example.com", 22, False),
        (HASHED_22, "localhost", 22, True),
        (HASHED_22, "otherhost", 22, False),
        (HASHED_10022, "localhost", 10022, True),
        (f"@revoked localhost {KEY}", "localhost", 22, False),
        (f"@cert-authority localhost {KEY}", "localhost", 22, False),
        ("# existing comment", "localhost", 22, False),
        ("", "localhost", 22, False),
    ],
)
def test_host_key_is_known(known_hosts, host, port, known):
    assert host_key_is_known(known_hosts, host, port) is known


@pytest.mark.parametrize("known_hosts", ["invalidentry", f"localhost {KEY}\nlocalhost ssh-ed25519"])
def test_host_key_is_known_invalid(known_hosts):
    with pytest.raises(ValueError, match="Invalid entry on line"):
        host_key_is_known(known_hosts, "localhost", 22)
