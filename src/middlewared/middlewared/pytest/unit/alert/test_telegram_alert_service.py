import json
from unittest.mock import Mock

from pydantic import ValidationError
import pytest

from middlewared.alert.service.telegram import TelegramAlertService
from middlewared.api.v28_0_0.alertservice_attributes import TelegramChat, TelegramServiceModel


def test_chats_accept_optional_thread_id():
    model = TelegramServiceModel(
        type="Telegram",
        bot_token="token",
        chats=[{"id": 111}, {"id": 222, "thread_id": 42}],
    )
    assert model.chats == [TelegramChat(id=111), TelegramChat(id=222, thread_id=42)]


def test_chats_must_not_be_empty():
    with pytest.raises(ValidationError):
        TelegramServiceModel(type="Telegram", bot_token="token", chats=[])


def test_legacy_chat_ids_are_converted_to_chats():
    model = TelegramServiceModel.model_validate(
        {
            "type": "Telegram",
            "bot_token": "token",
            "chat_ids": [111, 222],
        }
    )
    assert model.chats == [TelegramChat(id=111), TelegramChat(id=222)]
    assert "chat_ids" not in model.model_dump()


def test_send_sync_uses_per_chat_thread_id(monkeypatch):
    response = Mock()
    post = Mock(return_value=response)
    monkeypatch.setattr("middlewared.alert.service.telegram.requests.post", post)
    model = TelegramServiceModel(
        type="Telegram",
        bot_token="token",
        chats=[{"id": 111}, {"id": 222, "thread_id": 42}],
    )
    service = TelegramAlertService(Mock(), model)
    monkeypatch.setattr(service, "_format_alerts_sync", lambda *args: "alert")

    service.send_sync([], [], [])

    assert response.raise_for_status.call_count == 2
    assert [json.loads(call.kwargs["data"]) for call in post.call_args_list] == [
        {"chat_id": 111, "text": "alert", "parse_mode": "HTML"},
        {"chat_id": 222, "text": "alert", "parse_mode": "HTML", "message_thread_id": 42},
    ]
