import contextlib

from middlewared.test.integration.utils import call, mock


@contextlib.contextmanager
def fake_disks(disks):
    with mock("disk.get_disks", """
        def mock(self, name_filters=None):
            from dataclasses import asdict
            from functools import cached_property
            import inspect

            from middlewared.utils.disks_.disk_class import DiskEntry, iterate_disks

            def serialize(disk):
                return {
                    **asdict(disk),
                    **{
                        t[0]: getattr(disk, t[0])
                        for t in inspect.getmembers(DiskEntry, lambda v: isinstance(v, (cached_property, property)))
                    },
                }

            return [serialize(disk) for disk in iterate_disks()]
    """):
        get_disks = call("disk.get_disks")

    template = get_disks[-1]

    for i, (name, data) in enumerate(disks.items()):
        suffix = f"_fake{i + 1}"
        disk = template.copy()
        disk["identifier"] += suffix
        disk["serial"] += suffix
        disk["name"] = name
        disk["devpath"] = f"/dev/{name}"
        disk.update(**data)
        get_disks.append(disk)

    with mock("disk.get_disks", f"""
        def mock(self, name_filters=None):
            from types import SimpleNamespace

            wanted = None if name_filters is None else {{name.removeprefix("/dev/") for name in name_filters}}
            return [
                SimpleNamespace(**disk) for disk in {get_disks!r}
                if wanted is None or disk["name"] in wanted
            ]
    """):
        yield
