from __future__ import annotations

from typing import Any

from middlewared.api.base import dump
from middlewared.api.current import RsyncTaskCreate, RsyncTaskEntry, RsyncTaskOptions, RsyncTaskUpdate
from middlewared.service import LocalPathInfo, SharingTaskServicePart
import middlewared.sqlalchemy as sa
from middlewared.utils.cron import convert_db_format_to_schedule, convert_schedule_to_db_format

from .validate import validate_rsync_task


class RsyncTaskModel(sa.Model):
    __tablename__ = "tasks_rsync"

    id = sa.Column(sa.Integer(), primary_key=True)
    rsync_path = sa.Column(sa.String(255))
    rsync_dataset = sa.Column(sa.String(255), nullable=True)
    rsync_relative_path = sa.Column(sa.String(255), nullable=True)
    rsync_remotehost = sa.Column(sa.String(120), nullable=True)
    rsync_remoteport = sa.Column(sa.SmallInteger(), nullable=True)
    rsync_remotemodule = sa.Column(sa.String(120), nullable=True)
    rsync_ssh_credentials_id = sa.Column(sa.ForeignKey("system_keychaincredential.id"), index=True, nullable=True)
    rsync_desc = sa.Column(sa.String(120))
    rsync_minute = sa.Column(sa.String(100))
    rsync_hour = sa.Column(sa.String(100))
    rsync_daymonth = sa.Column(sa.String(100))
    rsync_month = sa.Column(sa.String(100))
    rsync_dayweek = sa.Column(sa.String(100))
    rsync_user = sa.Column(sa.String(60))
    rsync_recursive = sa.Column(sa.Boolean())
    rsync_times = sa.Column(sa.Boolean())
    rsync_compress = sa.Column(sa.Boolean())
    rsync_archive = sa.Column(sa.Boolean())
    rsync_delete = sa.Column(sa.Boolean())
    rsync_quiet = sa.Column(sa.Boolean())
    rsync_preserveperm = sa.Column(sa.Boolean())
    rsync_preserveattr = sa.Column(sa.Boolean())
    rsync_extra = sa.Column(sa.JSON(list))
    rsync_enabled = sa.Column(sa.Boolean())
    rsync_mode = sa.Column(sa.String(20))
    rsync_remotepath = sa.Column(sa.String(255))
    rsync_direction = sa.Column(sa.String(10))
    rsync_delayupdates = sa.Column(sa.Boolean())
    rsync_job = sa.Column(sa.JSON(None))


class RsyncTaskServicePart(SharingTaskServicePart[RsyncTaskEntry]):
    _datastore = "tasks.rsync"
    _datastore_prefix = "rsync_"
    _datastore_sql_filters = frozenset((
        "id", "path", "dataset", "relative_path", "remotehost", "remoteport", "remotemodule", "desc", "user",
        "recursive", "times", "compress", "archive", "delete", "quiet", "preserveperm", "preserveattr", "enabled",
        "mode", "remotepath", "direction",
    ))
    _entry = RsyncTaskEntry

    async def local_path_info(self, data: dict[str, Any]) -> LocalPathInfo | None:
        return LocalPathInfo(readonly_field="direction", readonly=data["direction"] == "PUSH")

    async def sharing_task_extend_context(self, rows: list[dict[str, Any]], extra: dict[str, Any]) -> Any:
        return {
            "task_state": await self.call2(self.s.rsynctask.get_task_state_context),
        }

    async def sharing_task_extend(self, data: dict[str, Any], service_context: Any) -> dict[str, Any]:
        convert_db_format_to_schedule(data)
        if job := await self.call2(self.s.rsynctask.get_task_state_job, service_context["task_state"], data["id"]):
            data["job"] = job
        return data

    async def compress(self, data: dict[str, Any]) -> dict[str, Any]:
        convert_schedule_to_db_format(data)
        return data

    async def do_create(self, data: RsyncTaskCreate, options: RsyncTaskOptions = RsyncTaskOptions()) -> RsyncTaskEntry:
        verrors, d = await validate_rsync_task(self, dump(data), "rsync_task_create", options)
        verrors.check()

        entry = await self._create(d)
        await (await self.call2(self.s.service.control, "RESTART", "cron")).wait(raise_error=True)
        return entry

    async def do_update(
        self, id_: int, data: RsyncTaskUpdate, options: RsyncTaskOptions = RsyncTaskOptions()
    ) -> RsyncTaskEntry:
        old = dump(await self.get_instance(id_))
        old.pop(self.locked_field)
        old.pop("job")
        if old["ssh_credentials"]:
            old["ssh_credentials"] = old["ssh_credentials"]["id"]

        new = {**old, **dump(data)}
        new.setdefault("validate_rpath", True)
        new.setdefault("ssh_keyscan", False)

        verrors, new = await validate_rsync_task(self, new, "rsync_task_update", options)
        verrors.check()

        entry = await self._update(id_, new)
        await (await self.call2(self.s.service.control, "RESTART", "cron")).wait(raise_error=True)
        return entry

    async def do_delete(self, id_: int) -> None:
        await self._delete(id_)
        for klass in ("RsyncSuccess", "RsyncFailed"):
            await self.call2(self.s.alert.oneshot_delete, klass, id_)
        await (await self.call2(self.s.service.control, "RESTART", "cron")).wait(raise_error=True)
