from urllib.parse import parse_qs, urlparse

import pytest

from incidents import engine, telegram
from incidents.models import Incident, Notification
from incidents.notifiers import TelegramCallNotifier


@pytest.fixture
def bot(settings, monkeypatch):
    """Configure the bot and record Bot API calls instead of sending them."""
    settings.COLDCHAIN = {
        **settings.COLDCHAIN,
        "TELEGRAM_BOT_TOKEN": "test-token",
        "TELEGRAM_BOT_USERNAME": "coldchain_bot",
        "TELEGRAM_WEBHOOK_SECRET": "s3cret",
        "NOTIFY_CHANNELS": ["telegram", "call"],
    }
    calls = []
    monkeypatch.setattr(
        telegram, "api_call", lambda method, payload, **kw: calls.append((method, payload))
    )
    return calls


@pytest.fixture
def phone_calls(monkeypatch):
    calls = []

    class Response:
        def raise_for_status(self):
            pass

    def get(url, params=None, timeout=None):
        calls.append(params)
        return Response()

    monkeypatch.setattr("incidents.notifiers.requests.get", get)
    return calls


def start(chat_id, token, chat_type="private"):
    return {"message": {"chat": {"id": chat_id, "type": chat_type}, "text": f"/start {token}"}}


def press(chat_id, notification):
    query = {"id": "q", "from": {"id": chat_id}, "data": f"ack:{notification.pk}"}
    return {"callback_query": query}


def token_for(user):
    return parse_qs(urlparse(telegram.link_url(user)).query)["start"][0]


def test_start_with_signed_token_links_the_account(bot, n1):
    token = token_for(n1)
    assert len(token) <= 64
    telegram.handle_update(start(42, token))
    n1.refresh_from_db()
    assert n1.telegram_chat_id == "42"


@pytest.mark.parametrize("token", ["", "1-9999999999-forged", "garbage"])
def test_start_with_a_bad_token_links_nothing(bot, n1, token):
    telegram.handle_update(start(42, token))
    n1.refresh_from_db()
    assert n1.telegram_chat_id == ""


def test_group_chats_are_ignored(bot, n1):
    telegram.handle_update(start(-42, token_for(n1), chat_type="group"))
    n1.refresh_from_db()
    assert n1.telegram_chat_id == ""


def test_webhook_requires_the_secret(bot, api, db):
    url = "/api/telegram/webhook/"
    assert api().post(url, {}, format="json").status_code == 403
    response = api().post(url, {}, format="json", HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN="s3cret")
    assert response.status_code == 200


def alert(fridge, level=1):
    incident = Incident.objects.create(
        fridge=fridge, type=Incident.Type.TEMPERATURE, current_level=level
    )
    engine.send_round(incident, incident.started_at)
    return incident


def test_button_acknowledges_only_from_the_right_chat(bot, fridge, n1):
    n1.telegram_chat_id = "42"
    n1.save()
    incident = alert(fridge)
    notification = Notification.objects.get(channel="telegram")
    button = bot[0][1]["reply_markup"]["inline_keyboard"][0][0]
    assert button["callback_data"] == f"ack:{notification.pk}"

    telegram.handle_update(press(999, notification))
    incident.refresh_from_db()
    assert incident.status == Incident.Status.OPEN

    telegram.handle_update(press(42, notification))
    incident.refresh_from_db()
    assert incident.status == Incident.Status.ACKNOWLEDGED and incident.acked_by == n1


def test_nobody_is_called_at_level_1(bot, phone_calls, fridge, n1):
    n1.telegram_username = "nadia"
    n1.save()
    alert(fridge, level=1)
    assert phone_calls == []


def test_level_3_calls_with_a_short_text(bot, phone_calls, fridge, n1):
    n1.telegram_username = "@nadia"
    n1.save()
    alert(fridge, level=3)
    assert phone_calls[0]["user"] == "@nadia"
    assert len(phone_calls[0]["text"]) <= TelegramCallNotifier.max_length
