"""Notification channels.

Each channel implements `Notifier.send(notification, message)` and raises on failure.
The escalation engine only deals with this interface, so adding a channel (SMS gateway,
GSM call, ...) means writing a new class and registering it in `NOTIFIERS`.
"""

from dataclasses import dataclass

import requests
from django.conf import settings
from django.core.mail import send_mail

from . import telegram
from .models import Notification


@dataclass
class Message:
    title: str
    body: str
    urgent: bool = False
    # Per-notification links; None for informational messages (end of incident).
    ack_api_url: str | None = None
    ack_page_url: str | None = None


class Notifier:
    channel: str

    def send(self, notification, message):
        raise NotImplementedError


class NtfyNotifier(Notifier):
    """Push notification through ntfy, with a « Je prends en charge » action button."""

    channel = Notification.Channel.NTFY
    timeout = 10

    def send(self, notification, message):
        config = settings.COLDCHAIN
        payload = {
            "topic": notification.user.ntfy_topic,
            "title": message.title,
            "message": message.body,
            "priority": 5 if message.urgent else 4,
            "tags": ["rotating_light" if message.urgent else "warning"]
            if message.ack_api_url
            else ["white_check_mark"],
        }
        if message.ack_api_url:
            payload["click"] = message.ack_page_url
            payload["actions"] = [
                {
                    "action": "http",
                    "label": "Je prends en charge",
                    "url": message.ack_api_url,
                    "method": "POST",
                    "clear": True,
                },
                {"action": "view", "label": "Ouvrir", "url": message.ack_page_url},
            ]
        headers = (
            {"Authorization": f"Bearer {config['NTFY_TOKEN']}"} if config["NTFY_TOKEN"] else {}
        )
        response = requests.post(
            config["NTFY_SERVER"].rstrip("/"), json=payload, headers=headers, timeout=self.timeout
        )
        response.raise_for_status()


class EmailNotifier(Notifier):
    channel = Notification.Channel.EMAIL

    def send(self, notification, message):
        body = message.body
        if message.ack_page_url:
            body += f"\n\nPrendre en charge l'incident :\n{message.ack_page_url}"
        send_mail(f"[Cold Chain] {message.title}", body, None, [notification.user.email])


class TelegramNotifier(Notifier):
    """Message from the project's bot, with a « Je prends en charge » button."""

    channel = Notification.Channel.TELEGRAM

    def send(self, notification, message):
        payload = {
            "chat_id": notification.user.telegram_chat_id,
            "text": f"{message.title}\n\n{message.body}",
        }
        if message.ack_api_url:
            buttons = [[{"text": "Je prends en charge", "callback_data": f"ack:{notification.pk}"}]]
            # Telegram refuses buttons pointing to localhost / plain HTTP.
            if message.ack_page_url.startswith("https://"):
                buttons.append([{"text": "Ouvrir", "url": message.ack_page_url}])
            payload["reply_markup"] = {"inline_keyboard": buttons}
        telegram.api_call("sendMessage", payload)


class TelegramCallNotifier(Notifier):
    """Telegram voice call reading the alert aloud, through the CallMeBot service
    (the Bot API cannot place calls). A call cannot acknowledge an incident."""

    channel = Notification.Channel.CALL
    url = "https://api.callmebot.com/start.php"
    timeout = 20
    max_length = 256

    def send(self, notification, message):
        response = requests.get(
            self.url,
            params={
                "user": f"@{notification.user.telegram_username.lstrip('@')}",
                "text": f"Alerte Cold Chain. {message.title}. {message.body}"[: self.max_length],
                "lang": settings.COLDCHAIN["CALL_LANGUAGE"],
                "rpt": 2,
                "cc": "missed",
            },
            timeout=self.timeout,
        )
        response.raise_for_status()


NOTIFIERS = {
    notifier.channel: notifier
    for notifier in (NtfyNotifier(), EmailNotifier(), TelegramNotifier(), TelegramCallNotifier())
}


def channels_for(user):
    """Channels on which `user` can be reached, among the enabled ones."""
    reachable = {
        Notification.Channel.NTFY: bool(user.ntfy_topic),
        Notification.Channel.EMAIL: bool(user.email),
        Notification.Channel.TELEGRAM: bool(
            user.telegram_chat_id and settings.COLDCHAIN["TELEGRAM_BOT_TOKEN"]
        ),
        Notification.Channel.CALL: bool(user.telegram_username),
    }
    return [
        channel
        for channel in settings.COLDCHAIN["NOTIFY_CHANNELS"]
        if channel in NOTIFIERS and reachable.get(channel)
    ]
