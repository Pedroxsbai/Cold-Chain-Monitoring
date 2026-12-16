import time

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from incidents import telegram

UPDATES = ["message", "callback_query"]


class Command(BaseCommand):
    help = "Bot Telegram : --set-webhook en production, sinon écoute continue (développement)."

    def add_arguments(self, parser):
        parser.add_argument("--set-webhook", action="store_true")

    def handle(self, *args, **options):
        config = settings.COLDCHAIN
        if not config["TELEGRAM_BOT_TOKEN"]:
            raise CommandError("TELEGRAM_BOT_TOKEN est vide dans backend/.env.")
        if options["set_webhook"]:
            if not config["TELEGRAM_WEBHOOK_SECRET"]:
                raise CommandError("TELEGRAM_WEBHOOK_SECRET est vide dans backend/.env.")
            url = f"{config['API_BASE_URL'].rstrip('/')}/api/telegram/webhook/"
            telegram.api_call(
                "setWebhook",
                {
                    "url": url,
                    "secret_token": config["TELEGRAM_WEBHOOK_SECRET"],
                    "allowed_updates": UPDATES,
                },
            )
            self.stdout.write(f"Webhook enregistré : {url}")
            return

        # Telegram refuses polling while a webhook is set.
        telegram.api_call("deleteWebhook", {})
        self.stdout.write("Écoute du bot (Ctrl+C pour arrêter)…")
        offset = 0
        try:
            while True:
                try:
                    updates = telegram.api_call(
                        "getUpdates",
                        {"offset": offset, "timeout": 25, "allowed_updates": UPDATES},
                        timeout=35,
                    )
                except telegram.TelegramError as error:
                    self.stderr.write(str(error))
                    time.sleep(5)
                    continue
                for update in updates:
                    offset = update["update_id"] + 1
                    telegram.handle_update(update)
        except KeyboardInterrupt:
            pass
