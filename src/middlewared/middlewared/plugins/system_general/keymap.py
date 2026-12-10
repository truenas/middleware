from __future__ import annotations

from typing import TYPE_CHECKING

from middlewared.utils import run
from middlewared.utils.boot.models import BootUpdateInitramfsOptions

if TYPE_CHECKING:
    from middlewared.service import ServiceContext


async def set_kbdlayout(context: ServiceContext) -> None:
    await context.middleware.call("etc.generate", "keyboard")
    await run(["setupcon"], check=False)
    await context.call2(context.s.boot.update_initramfs, BootUpdateInitramfsOptions(force=True))
