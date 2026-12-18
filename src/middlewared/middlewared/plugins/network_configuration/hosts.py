HOSTS_FILE_EARMARKER = "# STATIC ENTRIES"


def read_etc_hosts_file() -> list[str]:
    """Returns the static entries that follow the earmarker line in /etc/hosts.
    An absent file or an absent earmarker gives an empty list.
    """
    try:
        with open("/etc/hosts") as f:
            lines = f.read().splitlines()
    except FileNotFoundError:
        return []

    try:
        start_pos = lines.index(HOSTS_FILE_EARMARKER) + 1
    except ValueError:
        return []

    return [entry for line in lines[start_pos:] if (entry := line.strip())]
