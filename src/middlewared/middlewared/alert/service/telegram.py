from __future__ import annotations

import html
import json
from typing import Any

import requests

from middlewared.alert.base import Alert, ThreadedAlertService
from middlewared.api.current import TelegramServiceModel
from middlewared.utils.network import INTERNET_TIMEOUT


class TelegramAlertService(ThreadedAlertService[TelegramServiceModel]):
    title = "Telegram"

    def send_sync(self, alerts: list[Alert[Any]], gone_alerts: list[Alert[Any]], new_alerts: list[Alert[Any]]) -> None:
        token = self.attributes.bot_token.get_secret_value()
        for chat_id in self.attributes.chat_ids:
            payload: dict[str, Any] = {
                "chat_id": chat_id,
                "text": html.escape(self._format_alerts_sync(alerts, gone_alerts, new_alerts)),
                "parse_mode": "HTML",
            }
            if self.attributes.message_thread_id is not None:
                payload["message_thread_id"] = self.attributes.message_thread_id
            r = requests.post(
                f"https://api.telegram.org/bot{token}/sendMessage",
                headers={"Content-type": "application/json"},
                data=json.dumps(payload),
                timeout=INTERNET_TIMEOUT,
            )
            r.raise_for_status()
