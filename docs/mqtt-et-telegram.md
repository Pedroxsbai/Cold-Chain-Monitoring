# MQTT et Telegram

> Écarts avec le cahier des charges, à justifier dans le rapport : le §8 prévoyait « sans
> Telegram » et un appel par module GSM ; MQTT était en option (§5).

```
ESP8266 ──MQTT/TLS──> EMQX Serverless ──règle HTTP──> /api/mqtt/ingest/ (Django)
Django ──> API Bot Telegram (message + bouton)  ·  CallMeBot (appel vocal)
```

## 1. Broker MQTT gratuit : EMQX Serverless

Quota gratuit mensuel : 1 million de minutes de connexion, 1 Go, 1 million d'actions de
règle ([tarifs](https://docs.emqx.com/en/cloud/latest/price/plans.html), consultés le
16/12/2026). Au-delà, l'usage est facturé : fixer la limite de dépense à 0 dans la console.

Son connecteur « HTTP Server » transmet chaque message à l'API. Django n'a donc pas besoin
de rester connecté au broker, ce qui convient à PythonAnywhere gratuit.

1. Créer un compte sur https://www.emqx.com/en/cloud puis un déploiement **Serverless**.
2. *Authentication* : ajouter l'utilisateur `coldchain-node` avec un mot de passe long.
3. *Overview* : noter l'adresse du broker et télécharger le certificat CA.
4. Dans `backend/.env` : `MQTT_WEBHOOK_TOKEN=<long secret aléatoire>`.
5. *Data Integration* → connecteur **HTTP Server** vers
   `https://USERNAME.pythonanywhere.com`.
6. Règle, avec le SQL :

   ```sql
   SELECT payload FROM "coldchain/+/measurements"
   ```

   Action HTTP : méthode `POST`, chemin `/api/mqtt/ingest/`, en-têtes
   `Content-Type: application/json` et `X-Mqtt-Token: <le secret>`, corps `${payload}`.

### Nœud

Dans Arduino IDE, installer la bibliothèque **PubSubClient**. Ajouter les lignes MQTT de
`secrets.example.h` à `secrets.h` (certificat CA compris), puis mettre
`#define USE_MQTT 1` dans `config.h`.

La publication est en QoS 0 : le nœud ne sait pas si le serveur a accepté la mesure. Un
message rejeté apparaît dans le journal (clé invalide) ou par un nœud « hors ligne ».

### Essai local, sans compte cloud

Avec Mosquitto installé sur le PC (configuré pour écouter sur le réseau local) :

```bash
python manage.py mqtt_subscriber     # MQTT_HOST=localhost, MQTT_PORT=1883 par défaut
```

Pour EMQX depuis un PC : `MQTT_HOST`, `MQTT_PORT=8883`, `MQTT_TLS=True`, `MQTT_USERNAME`,
`MQTT_PASSWORD`. Ne pas lancer l'abonné **et** la règle HTTP sur la même base : chaque
mesure serait enregistrée deux fois.

## 2. Messages Telegram

1. Dans Telegram, ouvrir **@BotFather** → `/newbot` → copier le jeton.
2. Dans `backend/.env` :

   ```ini
   TELEGRAM_BOT_TOKEN=<jeton>
   TELEGRAM_BOT_USERNAME=<nom_du_bot, sans @>
   TELEGRAM_WEBHOOK_SECRET=<long secret aléatoire, lettres et chiffres>
   NOTIFY_CHANNELS=ntfy,email,telegram,call
   ```

3. En production, une seule fois : `python manage.py telegram_bot --set-webhook`
   (`API_BASE_URL` doit être l'adresse HTTPS publique).
   En local : laisser tourner `python manage.py telegram_bot`.
4. Chaque utilisateur : *Mon profil* → **Connecter Telegram** → « Démarrer ».

`/stop` dans la conversation désactive les alertes.

## 3. Appels Telegram

L'API des bots ne sait pas appeler. Les appels passent par le service gratuit
[CallMeBot](https://www.callmebot.com/telegram-call-api/), qui lit l'alerte à voix haute.

1. Chaque utilisateur envoie `/start` à **@CallMeBot_txtbot**.
2. Dans *Mon profil*, il saisit son nom d'utilisateur Telegram.

Règles : appel au niveau 3, et au niveau 2 quand l'excursion dépasse 4 h
(`CALL_N2_AFTER_HOURS`). Un appel ne vaut pas prise en charge.

Limites :

- Service tiers : il reçoit le nom d'utilisateur et le texte de l'alerte.
- Texte limité à 256 caractères ; aucune garantie de service en version gratuite.
- CallMeBot signale que les appels vers Telegram sur iOS n'ont pas de son ; une copie
  écrite est envoyée en cas d'appel manqué.
- « Envoyée » signifie que CallMeBot a répondu, pas que la personne a décroché.

## 4. Mise à jour du serveur

```bash
git pull && pip install -r backend/requirements.txt
cd backend && python manage.py migrate && python manage.py collectstatic --noinput
```

Puis renvoyer le build React (étape 5 du guide de déploiement) et **Reload**.
