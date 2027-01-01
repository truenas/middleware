"""
Write the `api/versions` file of a 27 branch, which has no `--freeze-api`.

`PYTHONPATH` must be a checkout of that branch, with `api/base/server/doc.py` and `utils/pydantic_.py` from master.
"""

import asyncio
import os
import sys

from middlewared.api.base.server.doc import APIDumper, freeze
from middlewared.api.base.server.method import Method
from middlewared.main import Middleware


async def main() -> None:
    middleware = Middleware(print_version=False)
    middleware._Middleware__plugins_load()
    api = middleware._load_apis()["current"]
    Method.removed_in = property(lambda method: getattr(method.methodobj, "_removed_in", None))
    for event in api.events:
        event.event.setdefault("removed_in", None)

    dumper = APIDumper(api.version, api.version, api, middleware.role_manager, keep_refs=True)
    sys.stdout.write(freeze(await dumper.dump()))


asyncio.run(main())
sys.stdout.flush()
os._exit(0)
