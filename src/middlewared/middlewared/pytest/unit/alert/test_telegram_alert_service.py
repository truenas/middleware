import json
from unittest.mock import Mock

from pydantic import ValidationError
import pytest

from middlewared.alert.service.telegram import TelegramAlertService
from middlewared.api.v28_0_0.alertservice_attributes import TelegramServiceModel


def test_message_thread_id_is_optional():
    model = TelegramServiceModel(type="Telegram", bot_token="token", chat_ids=[111])
    assert model.message_thread_id is None


def test_message_thread_id_allowed_with_single_chat_id():
    model = TelegramServiceModel(type="Telegram", bot_token="token", chat_ids=[111], message_thread_id=42)
    assert model.message_thread_id == 42


def test_message_thread_id_rejected_with_multiple_chat_ids():
    with pytest.raises(ValidationError, match="Message thread ID can only be used with a single chat ID"):
        TelegramServiceModel(type="Telegram", bot_token="token", chat_ids=[111, 222], message_thread_id=42)


def test_send_sync_includes_message_thread_id(monkeypatch):
    response = Mock()
    post = Mock(return_value=response)
    monkeypatch.setattr("middlewared.alert.service.telegram.requests.post", post)
    model = TelegramServiceModel(type="Telegram", bot_token="token", chat_ids=[111], message_thread_id=42)
    service = TelegramAlertService(Mock(), model)
    monkeypatch.setattr(service, "_format_alerts_sync", lambda *args: "alert")

    service.send_sync([], [], [])

    response.raise_for_status.assert_called_once()
    assert json.loads(post.call_args.kwargs["data"]) == {
        "chat_id": 111,
        "text": "alert",
        "parse_mode": "HTML",
        "message_thread_id": 42,
    }


def test_send_sync_omits_message_thread_id_when_not_set(monkeypatch):
    response = Mock()
    post = Mock(return_value=response)
    monkeypatch.setattr("middlewared.alert.service.telegram.requests.post", post)
    model = TelegramServiceModel(type="Telegram", bot_token="token", chat_ids=[111, 222])
    service = TelegramAlertService(Mock(), model)
    monkeypatch.setattr(service, "_format_alerts_sync", lambda *args: "alert")

    service.send_sync([], [], [])

    assert post.call_count == 2
    assert [json.loads(call.kwargs["data"]) for call in post.call_args_list] == [
        {"chat_id": 111, "text": "alert", "parse_mode": "HTML"},
        {"chat_id": 222, "text": "alert", "parse_mode": "HTML"},
    ]
