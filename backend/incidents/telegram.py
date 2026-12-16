"""Telegram bot: account linking and the « Je prends en charge » button.

Updates arrive either on the webhook (production) or through long polling
(`manage.py telegram_bot`, local development); both call `handle_update`.
"""

import logging
import time

import requests
from django.conf import settings
from django.utils.crypto import constant_time_compare, salted_hmac

from accounts.models import User
from audit.models import EventLog
from audit.services import log_event

from . import services
from .models import Notification

logger = logging.getLogger(__name__)

SALT = "coldchain.telegram-link"
LINK_MAX_AGE_SECONDS = 3600


class TelegramError(Exception):
    """A failed Bot API call. Its message never contains the bot token."""


def api_call(method, payload, timeout=10):
    token = settings.COLDCHAIN["TELEGRAM_BOT_TOKEN"]
    try:
        response = requests.post(
            f"https://api.telegram.org/bot{token}/{method}", json=payload, timeout=timeout
        )
        data = response.json()
    except (requests.RequestException, ValueError) as error:
        # The original message would include the URL, hence the token.
        raise TelegramError(f"{method} : {type(error).__name__}") from None
    if not data.get("ok"):
        raise TelegramError(f"{method} : {data.get('description', 'refusé')}")
    return data.get("result")


# --- Account linking --------------------------------------------------------------------


def _signature(body):
    return salted_hmac(SALT, body, algorithm="sha256").hexdigest()[:32]


def link_url(user):
    """t.me link that sends `/start <token>` to the bot. A start parameter is limited to
    64 characters among A-Z a-z 0-9 _ -, hence this compact signed format."""
    body = f"{user.pk}-{int(time.time()) + LINK_MAX_AGE_SECONDS}"
    bot = settings.COLDCHAIN["TELEGRAM_BOT_USERNAME"].lstrip("@")
    return f"https://t.me/{bot}?start={body}-{_signature(body)}"


def user_from_link_token(token):
    try:
        user_id, expires, signature = token.split("-")
        expired = int(expires) < time.time()
        if expired or not constant_time_compare(signature, _signature(f"{user_id}-{expires}")):
            return None
        return User.objects.filter(pk=int(user_id), is_active=True).first()
    except ValueError:
        return None


def link(user, chat_id):
    # One chat belongs to one account.
    User.objects.filter(telegram_chat_id=chat_id).exclude(pk=user.pk).update(telegram_chat_id="")
    user.telegram_chat_id = chat_id
    user.save(update_fields=["telegram_chat_id"])
    log_event(EventLog.Type.OBJECT_UPDATED, actor=user, obj=user, action="telegram_link")


def unlink(user):
    if not user.telegram_chat_id:
        return
    user.telegram_chat_id = ""
    user.save(update_fields=["telegram_chat_id"])
    log_event(EventLog.Type.OBJECT_UPDATED, actor=user, obj=user, action="telegram_unlink")


# --- Updates ----------------------------------------------------------------------------


def handle_update(update):
    """Process one update. Never raises: Telegram would deliver it again and again."""
    try:
        if "callback_query" in update:
            _on_button(update["callback_query"])
        elif "message" in update:
            _on_message(update["message"])
    except Exception:
        logger.exception("Échec du traitement d'une mise à jour Telegram")


def _on_message(message):
    chat = message.get("chat", {})
    # Private chats only: in a group, anyone could press the buttons.
    if chat.get("type") != "private":
        return
    chat_id = str(chat["id"])
    command, _, argument = message.get("text", "").partition(" ")
    if command == "/start":
        user = user_from_link_token(argument.strip())
        if user is None:
            reply = "Ouvrez le lien « Connecter Telegram » depuis votre profil Cold Chain."
        else:
            link(user, chat_id)
            reply = f"Compte {user.email} connecté. Les alertes arriveront ici. /stop pour arrêter."
    elif command == "/stop":
        for user in User.objects.filter(telegram_chat_id=chat_id):
            unlink(user)
        reply = "Alertes Telegram désactivées."
    else:
        return
    api_call("sendMessage", {"chat_id": chat_id, "text": reply})


def _on_button(query):
    action, _, notification_id = query.get("data", "").partition(":")
    if action != "ack" or not notification_id.isdigit():
        return
    chat_id = str(query.get("from", {}).get("id", ""))
    notification = (
        Notification.objects.select_related("incident", "user")
        .filter(pk=int(notification_id), user__is_active=True, user__telegram_chat_id=chat_id)
        .first()
    )
    if notification is None:
        answer = "Ce compte Telegram n'est pas autorisé."
    else:
        try:
            services.acknowledge_from_notification(notification)
            answer = f"Incident #{notification.incident_id} pris en charge."
        except services.IncidentActionError as error:
            answer = str(error)
    api_call(
        "answerCallbackQuery",
        {"callback_query_id": query["id"], "text": answer, "show_alert": True},
    )
