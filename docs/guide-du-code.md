# Guide du code — Cold Chain Monitoring (hors frontend)

Ce document décrit l'arborescence du projet et, pour chaque fichier important, ce que fait le code. Le frontend React (`frontend/`) est volontairement exclu.

## 1. Vue d'ensemble

```
ESP8266 + DHT11 ──(HTTPS, clé de nœud)──> API Django ──> SQLite
                                              ▲   │
cron-job.org ── POST /api/engine/tick/ ───────┘   └──> ntfy.sh (push) · Gmail (e-mail)
chaque minute
```

Le nœud ne fait que **mesurer et envoyer**. Toute la logique (incidents, escalade, alertes) est sur le serveur. Sur PythonAnywhere (compte gratuit), aucun processus ne tourne en permanence : c'est **cron-job.org** qui appelle `/api/engine/tick/` chaque minute pour faire avancer le moteur.

## 2. Arborescence

```
Projet/
├── README.md                      Installation, API, moteur, simulation
├── .gitignore                     Exclut .env, secrets.h, *.sqlite3, node_modules…
├── docs/
│   ├── cahier-des-charges.md      Cahier des charges d'origine
│   ├── deploiement-pythonanywhere.md   Guide de déploiement en 12 étapes
│   └── guide-du-code.md           Ce document
├── deploy/
│   └── pythonanywhere_wsgi.py     Modèle du fichier WSGI de PythonAnywhere
├── firmware/
│   ├── README.md                  Câblage, Arduino IDE, dépannage
│   ├── cold_chain_node/           Le programme du nœud
│   │   ├── cold_chain_node.ino    Programme principal
│   │   ├── config.h               Réglages (broche, capteur, intervalle)
│   │   ├── root_ca.h              Certificats racines Let's Encrypt (HTTPS)
│   │   ├── secrets.example.h      Modèle de secrets.h (Wi-Fi, URL, clé)
│   │   └── secrets.h              (local, jamais versionné)
│   └── examples/                  Premiers essais (lecture DHT, envoi simple)
└── backend/
    ├── manage.py                  Point d'entrée des commandes Django
    ├── requirements.txt           Dépendances de production
    ├── requirements-dev.txt       pytest, freezegun, ruff
    ├── pytest.ini · pyproject.toml   Configuration des tests et du linter
    ├── conftest.py                Fixtures de test partagées
    ├── .env                       (local/serveur, jamais versionné)
    ├── config/                    Configuration du projet Django
    ├── accounts/                  Utilisateurs, connexion, mots de passe
    ├── monitoring/                Frigos, nœuds, mesures, chaînes d'escalade
    ├── incidents/                 Incidents, moteur d'alertes, notifications
    ├── audit/                     Journal d'événements en ajout seul
    ├── common/                    Utilitaires partagés (dates, pagination)
    └── scripts/simulate_node.py   Simulateur de nœud
```

Chaque application Django suit le même schéma : `models.py` (tables), `serializers.py` (JSON), `views.py` (endpoints), `services.py` (logique métier), `admin.py` (interface `/admin/`), `tests.py` / `test_*.py` (tests), `migrations/` (évolution de la base).

---

## 3. `backend/config/` — le projet Django

### `settings.py`
Tous les réglages. Les valeurs sensibles ou propres à l'environnement viennent de **variables d'environnement**, lues dans `backend/.env` grâce à `python-dotenv`.

| Bloc | Rôle |
| --- | --- |
| `env_bool`, `env_list` | Petites fonctions pour lire un booléen ou une liste séparée par des virgules |
| `SECRET_KEY` | Obligatoire (`os.environ[...]`) : le serveur refuse de démarrer sans |
| `INSTALLED_APPS` | Django + DRF + SimpleJWT (avec liste noire) + CORS + django-filter + les 4 applications locales |
| `MIDDLEWARE` | WhiteNoise juste après SecurityMiddleware : il sert l'admin et le build React |
| `DATABASES` | SQLite avec `timeout=20` : le serveur web et le moteur écrivent en même temps, il faut attendre les verrous |
| `AUTH_USER_MODEL` | Utilisateur personnalisé `accounts.User` |
| `TIME_ZONE` | `Africa/Casablanca` par défaut |
| `FRONTEND_DIST` / `WHITENOISE_ROOT` | Dossier `frontend/dist` : s'il existe, WhiteNoise le sert à la racine du site |
| `REST_FRAMEWORK` | JWT par défaut, `IsAuthenticated` par défaut, filtres django-filter, pagination, limitations de débit `auth` (10/min) et `ack` (30/min) |
| `SIMPLE_JWT` | Jeton d'accès 15 min, jeton de rafraîchissement 1 jour, rotation et liste noire |
| `EMAIL_*` | Envoi d'e-mails (console en dev, SMTP Gmail en production) |
| **`COLDCHAIN`** | Le dictionnaire de tous les réglages du moteur (voir ci-dessous) |
| `LOGGING` | Journaux console du moteur |
| Bloc `not DEBUG` | En production : cookies sécurisés, proxy SSL, `CSRF_TRUSTED_ORIGINS` |

Le dictionnaire `COLDCHAIN` contient les réglages que vous pouvez changer dans `.env` :

| Clé | Défaut | Rôle |
| --- | --- | --- |
| `OFFLINE_AFTER_MINUTES` | 45 | Silence avant l'incident « nœud hors ligne » |
| `CONSECUTIVE_OUT_OF_RANGE` | 2 | Mesures hors plage d'affilée pour ouvrir un incident |
| `NOTIFY_EVERY_MINUTES` | 20 | Délai entre deux relances |
| `ESCALATE_N2_AFTER_ROUNDS` / `N3` | 4 / 8 | Nombre de relances avant d'ajouter N2 puis N3 |
| `SEVERITY_HOURS` | 5, 8 | Durées d'excursion qui déclenchent une alerte immédiate à tous |
| `RESUME_AFTER_ACK_MINUTES` | 120 | Reprise de l'escalade si la prise en charge n'a rien résolu |
| `ACK_LINK_MAX_AGE_HOURS` | 24 | Durée de validité d'un lien de prise en charge |
| `NOTIFY_CHANNELS` | ntfy,email | Canaux activés |
| `PUBLIC_BASE_URL` / `API_BASE_URL` | — | Adresses placées dans les liens des notifications |
| `ENGINE_TICK_TOKEN` | vide | Jeton pour déclencher le moteur à distance (endpoint désactivé s'il est vide) |
| `BACKUP_DIR` / `BACKUP_KEEP` | `backups/` / 14 | Dossier et nombre de sauvegardes conservées |

> `MEASUREMENT_INTERVAL_MINUTES` existe dans ce dictionnaire mais n'est lu par aucun code : l'intervalle réel est fixé dans `firmware/cold_chain_node/config.h`.

### `urls.py`
Table des routes.
- `admin/` : l'admin Django.
- `api/auth/…` : `login`, `refresh`, `logout`, `me`, `password/change`, `password/reset`, `password/reset/confirm`.
- `api/measurements/` : réception des mesures (nœud) et historique (utilisateur).
- `api/ack/<token>/` : lien de prise en charge des notifications.
- `api/engine/tick/` : déclencheur du moteur.
- `api/…` (routeur DRF) : `fridges`, `devices`, `escalation`, `incidents`, `events`, `users`.
- Dernière ligne : tout ce qui n'est ni `api/`, ni `admin/`, ni `static/` renvoie vers la vue `frontend` (les pages de l'application React).

### `views.py`
Une seule vue, `frontend(request)`. Elle renvoie `frontend/dist/index.html` avec `Cache-Control: no-cache` pour que chaque nouveau build soit visible immédiatement. Si le build est absent, elle répond 503 avec un message explicite.

### `wsgi.py`, `asgi.py`
Points d'entrée standard Django pour les serveurs web. Sur PythonAnywhere, c'est `deploy/pythonanywhere_wsgi.py` qui est utilisé à la place.

### `tests.py`
Tests de l'endpoint `tick` (404 sans jeton configuré, 403 avec un mauvais jeton, 200 avec ouverture d'un incident hors ligne), des routes de l'application React, du 503 sans build, et de la commande `backup_db`.

---

## 4. `backend/accounts/` — utilisateurs et authentification

### `models.py`
- **`UserManager`** : crée les utilisateurs avec l'**e-mail** comme identifiant (pas de nom d'utilisateur). `create_superuser` force le rôle `admin`.
- **`User`** : étend `AbstractUser`. Champs ajoutés : `phone`, `role` (`responsible`, `supervisor`, `admin`) et `ntfy_topic` (le canal push personnel). La propriété `is_admin` vaut vrai pour le rôle `admin` ou un superutilisateur. Le niveau N1/N2/N3 n'est **pas** ici : il dépend du frigo et est porté par `EscalationChain`.

### `permissions.py`
`IsAdminRole` : autorise uniquement les administrateurs. Utilisée pour toutes les routes d'administration.

### `serializers.py`
- `ProfileSerializer` : le profil de l'utilisateur connecté (e-mail et rôle en lecture seule).
- `LoginSerializer` : connexion JWT par e-mail. Écrit dans le journal chaque succès et chaque échec, et renvoie le profil avec les jetons.
- `PasswordChangeSerializer`, `PasswordResetRequestSerializer`, `PasswordResetConfirmSerializer` : validation des formulaires de mot de passe (avec les règles de complexité de Django).
- `UserSerializer` : gestion des comptes par l'admin. Sans mot de passe fourni, le compte est créé avec un mot de passe inutilisable : l'utilisateur le choisit via « mot de passe oublié ».

### `views.py`
- `revoke_refresh_tokens` : met tous les jetons de rafraîchissement d'un utilisateur sur liste noire, ce qui force une nouvelle connexion.
- `LoginView` : connexion, limitée à 10 essais par minute.
- `ProfileView` : lire ou modifier son propre profil et son topic ntfy.
- `PasswordChangeView` : changement de mot de passe, puis déconnexion partout.
- `PasswordResetRequestView` : envoie un lien par e-mail. La réponse est identique que le compte existe ou non, pour ne pas révéler les adresses connues.
- `PasswordResetConfirmView` : vérifie le jeton du lien, applique le nouveau mot de passe.
- `UserViewSet` : CRUD des utilisateurs (admin). Interdit de supprimer son propre compte.

### `admin.py`
Affichage des utilisateurs dans `/admin/`.

---

## 5. `backend/monitoring/` — frigos, nœuds et mesures

### `models.py`
- **`Fridge`** : un frigo avec ses plages (`temp_min`/`temp_max`, `hum_min`/`hum_max` optionnelles), `max_excursion_hours` (10 h par défaut) et `is_active`. Des contraintes en base garantissent min < max. Les méthodes `is_temperature_in_range` et `is_humidity_in_range` disent si une valeur est dans la plage.
- **`Device`** : un nœud IoT, lié à un seul frigo (`OneToOne`). Il stocke seulement le **hash** de sa clé API (jamais la clé en clair). `generate_api_key`, `set_api_key`, `check_api_key` et `rotate_api_key` gèrent la clé ; `rotate_api_key` renvoie la nouvelle clé en clair, une seule fois. Champs de suivi : `last_seen`, `status` (inconnu, en ligne, hors ligne), `firmware`.
- **`EscalationChain`** : qui est prévenu à chaque niveau pour chaque frigo (N1, N2, N3). Un même utilisateur ne peut pas être inscrit deux fois au même niveau.
- **`Measurement`** : une lecture (température, humidité, `sensor_ok`, `received_at`). L'horodatage est posé par le **serveur** à la réception. Un index sur (frigo, date) accélère les graphiques.

### `authentication.py`
`DeviceKeyAuthentication` : authentifie un nœud avec le `device_id` du corps JSON et la clé de l'en-tête `X-Device-Key`. En cas de clé fausse, elle écrit `DEVICE_KEY_REJECTED` (avec l'IP) dans le journal puis renvoie 401. En cas de succès, `request.auth` contient le `Device`.

### `services.py` — la logique métier
- `fridges_for(user)` : les frigos visibles. L'admin voit tout ; les autres voient uniquement ceux dont ils font partie de la chaîne d'escalade.
- `with_dashboard_data(queryset)` : ajoute à chaque frigo sa dernière mesure et son incident en cours en une seule requête (évite des centaines de requêtes sur le tableau de bord).
- `fridge_status(...)` : calcule l'état affiché : `alert` (incident ouvert), `offline` (nœud absent, hors ligne ou silencieux) ou `normal`.
- `threshold_snapshot` / `log_threshold_changes` : comparent les seuils avant et après une modification et écrivent les différences dans le journal.
- **`record_measurement`** : enregistre une mesure, met à jour `last_seen` et `status` du nœud (et journalise `DEVICE_ONLINE` s'il revenait de hors ligne), puis appelle `engine.on_measurement`. Cet appel est dans un `try/except` : si le moteur plante, la mesure reste enregistrée et le nœud n'a pas à réessayer.

### `serializers.py`
- `ThresholdValidationMixin` : vérifie min < max en combinant les valeurs déjà en base et celles envoyées.
- `FridgeSerializer` : un frigo avec sa dernière mesure, son nœud, son incident en cours et son `status` calculé.
- `ThresholdSerializer` : modification des seuils seuls.
- `MeasurementSerializer` : lecture d'une mesure.
- `MeasurementIngestSerializer` : valide ce que le nœud envoie (température entre -50 et 80, humidité entre 0 et 100). Si `sensor_ok` vaut vrai, température et humidité sont obligatoires ; sinon elles peuvent être `null`.
- `DeviceSerializer`, `EscalationChainSerializer` : administration des nœuds et des chaînes.

### `views.py`
- `FridgeViewSet` : lecture pour tous les membres de la chaîne, écriture pour l'admin. Actions en plus : `thresholds` (modifier les seuils), `measurements` (série complète pour les graphiques, 24 h par défaut, un an maximum) et `export` (CSV compatible Excel français : séparateur `;`, virgule décimale, BOM UTF-8). Supprimer un frigo ayant un historique renvoie 409 : il faut le désactiver.
- `MeasurementPermission` : POST réservé aux nœuds (clé de nœud), GET réservé aux utilisateurs connectés.
- `MeasurementView` : **POST** = un nœud envoie une mesure (renvoie 201, ou 409 si le nœud n'est lié à aucun frigo) ; **GET** = historique paginé filtrable.
- `DeviceViewSet` : gestion des nœuds. La clé API n'est renvoyée qu'à la création ou via l'action `rotate-key`.
- `EscalationChainViewSet` : gestion des chaînes d'escalade.

### `management/commands/`
- `seed_demo.py` : crée un jeu de démonstration (3 utilisateurs N1/N2/N3, un frigo, le nœud `FRIGO-LAB-01`) et affiche la clé du nœud une seule fois.
- `backup_db.py` : sauvegarde SQLite avec l'API de sauvegarde en ligne de `sqlite3` (copie cohérente même pendant des écritures), nomme le fichier `db-AAAAMMJJ-HHMM.sqlite3`, et ne garde que les `BACKUP_KEEP` dernières.

### `admin.py`
Enregistre `Fridge`, `Device`, `EscalationChain` et `Measurement` dans `/admin/`.

---

## 6. `backend/incidents/` — le cœur du système

### `models.py`
- **`Incident`** : une anomalie sur un frigo, de la détection à la clôture. Cycle de vie : `open` → `acknowledged` (quelqu'un prend en charge) → `ended` (retour dans la plage, automatique) → `closed` (commentaire du N2 ou de l'admin). Une **contrainte en base** interdit deux incidents non terminés sur le même frigo. Types : température, humidité, nœud hors ligne, capteur défaillant.
  - Suivi de l'excursion : `excursion_minutes` additionne les périodes hors plage terminées ; `out_since` marque le début de la période en cours. `total_excursion_minutes()` renvoie la somme des deux (durée cumulée, période en cours incluse). `remaining_minutes` donne le temps restant avant le seuil des réactifs.
  - Escalade : `current_level`, `notification_count`, `last_notified_at`.
  - Autres champs : `severity_hours_reached`, `reagents_compromised`, `end_notified` (la notification de fin a-t-elle été envoyée), et les champs de prise en charge et de clôture.
- **`IncidentComment`** : commentaires sur un incident.
- **`Notification`** : une alerte envoyée à un utilisateur sur un canal. Elle garde son statut (en attente, envoyée, échec), son erreur éventuelle, `read_at` (lien ouvert) et `ack_used_at` (le lien de prise en charge ne sert qu'une fois).

### `engine.py` — le moteur d'alertes
Deux points d'entrée.

**`on_measurement(measurement)`**, appelée à chaque mesure reçue :
1. Si le frigo est inactif, ne fait rien.
2. Si le capteur est défaillant, écrit `SENSOR_FAILURE` ; si aucun incident n'est ouvert et que les N dernières lectures sont toutes invalides, ouvre un incident « capteur ».
3. Si la valeur est hors plage, écrit `MEASUREMENT_OUT_OF_RANGE`. S'il n'y a pas d'incident, il n'en ouvre un que si les `CONSECUTIVE_OUT_OF_RANGE` dernières mesures sont toutes hors plage (évite les fausses alertes d'une lecture isolée).
4. S'il y a un incident et que la mesure est revenue dans la plage, il le **termine** (`end_incident`).
5. Si la mesure est toujours hors plage, elle est rattachée à l'incident. Un incident « hors ligne » ou « capteur » se transforme en incident « température » ou « humidité » quand le nœud revient avec une valeur anormale.

**`tick(now)`**, appelée chaque minute :
1. `detect_offline_devices` : tout nœud muet depuis plus de `OFFLINE_AFTER_MINUTES` passe en hors ligne et ouvre un incident « hors ligne » (les nœuds jamais vus sont ignorés).
2. Pour chaque incident non terminé, `process_incident`.
3. Pour chaque incident terminé non notifié, `notify_end`.

Fonctions clés :

| Fonction | Rôle |
| --- | --- |
| `open_incident` | Crée l'incident. En cas de course entre deux processus, la contrainte d'unicité fait échouer le second, qui récupère celui qui existe |
| `end_incident` | Termine l'incident par un `UPDATE` conditionnel (une seule fois), fige la durée d'excursion |
| `last_readings_match` | Vérifie que les N dernières lectures remplissent une condition, et renvoie la plus ancienne (début de l'incident) |
| `level_for_round` | Niveau d'escalade du n-ième tour : N1 au début, N2 au 5ᵉ tour, N3 au 9ᵉ |
| `raise_level` | Monte le niveau (jamais en arrière) et l'écrit dans le journal |
| `process_incident` | Gère la gravité (alerte immédiate à tous aux seuils 5 h et 8 h), les **réactifs compromis** au seuil du frigo (10 h par défaut), la **reprise** après une prise en charge restée sans effet, et les relances périodiques |
| `recipients` | Utilisateurs actifs de la chaîne jusqu'au niveau demandé ; s'il n'y a personne, tous les admins |
| `alert_text` | Compose le titre et le texte de l'alerte (dernière mesure, plage autorisée, temps hors plage et temps restant) |
| `dispatch` | Envoie une notification sur son canal ; ne lève **jamais** d'exception, note l'échec et continue |
| `send_round` | Un tour de notifications : crée une `Notification` par destinataire et par canal, avec son lien de prise en charge |
| `notify_end` | Envoie « retour à la normale » à ceux qui ont été alertés, une seule fois |

Choix de conception : les notifications sont envoyées par `tick` uniquement, jamais pendant la requête du nœud, donc un canal lent ne bloque pas la réception des mesures.

### `notifiers.py` — les canaux
- `Message` : titre, texte, urgence, liens de prise en charge.
- `Notifier` : interface commune (`send`).
- `NtfyNotifier` : envoie à ntfy.sh, vers le topic de l'utilisateur, avec les boutons **« Je prends en charge »** (POST HTTP direct) et **« Ouvrir »**. Priorité 5 si urgent.
- `EmailNotifier` : envoie un e-mail avec le lien de prise en charge.
- `NOTIFIERS` : registre des canaux. Ajouter un SMS ou un appel = écrire une classe et l'enregistrer ici.
- `channels_for(user)` : canaux activés ET joignables pour cet utilisateur (topic ntfy renseigné, adresse e-mail présente).

### `ack.py` — liens de prise en charge signés
`make_token` signe l'identifiant de la notification avec `SECRET_KEY` et un horodatage (`django.core.signing`). `read_token` vérifie la signature et l'expiration (24 h). `ack_urls` fabrique les deux liens : l'URL de l'API pour le bouton ntfy, et l'URL de la page de l'application pour le téléphone.

### `services.py` — actions sur un incident
- `user_levels(user)` : niveau le plus haut de l'utilisateur sur chaque frigo.
- `can_acknowledge`, `can_close` : règles métier (on ne prend en charge qu'un incident ouvert ; on ne clôture qu'un incident terminé, par un N2 ou plus, ou un admin).
- `acknowledge` : prise en charge par un `UPDATE` conditionnel — si deux personnes cliquent en même temps, une seule gagne, l'autre reçoit une erreur.
- `add_comment`, `close` : commentaire et clôture, avec écriture dans le journal.

### `views.py`
- **`IncidentViewSet`** (lecture seule + actions) : liste filtrable par frigo, type, statut, dates, « actifs seulement » ; actions `ack`, `comments` et `close` (la clôture est réservée au N2 ou à l'admin, sinon 403 ; un conflit d'état renvoie 409).
- **`AckLinkView`** (publique, sans connexion) : le lien reçu sur le téléphone. `GET` affiche l'incident et note que la notification a été ouverte (**ce qui n'arrête pas l'escalade**). `POST` prend en charge l'incident, une seule fois par lien.
- **`EngineTickView`** : déclenche un cycle du moteur. Protégée par l'en-tête `X-Engine-Token`, comparé en temps constant (`hmac.compare_digest`) ; répond 404 si aucun jeton n'est configuré et 403 si le jeton est faux. Appelle `engine.tick()` puis `daily_backup_if_due()`.

### `daily_backup.py`
`daily_backup_if_due()` : la sauvegarde quotidienne, déclenchée par le tick faute de tâche planifiée gratuite. Après 3 h du matin (heure locale), si aucune sauvegarde du jour n'existe dans `backups/`, lance `backup_db`. Ne lève jamais d'exception : une sauvegarde ratée ne doit pas bloquer les alertes.

### `serializers.py`
`IncidentSerializer` ajoute les actions autorisées à l'utilisateur courant (`can_ack`, `can_close`) ; `IncidentDetailSerializer` ajoute commentaires et notifications ; `CloseIncidentSerializer` valide le commentaire de clôture.

### `management/commands/run_alert_engine.py`
Lance le moteur en continu avec APScheduler (toutes les `TICK_SECONDS`), ou une seule fois avec `--once`. Utile en local ou sur un serveur classique ; **non utilisé sur PythonAnywhere gratuit**, où cron-job.org joue ce rôle.

---

## 7. `backend/audit/` — journal d'événements

### `models.py`
`EventLog` est un journal **en ajout seul** : on peut créer des lignes, jamais les modifier ni les supprimer (`save` sur une ligne existante, `delete` et `update` de masse lèvent `PermissionError`). Il liste tous les types d'événements : mesures hors plage, nœud hors/en ligne, clé refusée, cycle de vie des incidents, notifications, changements de seuil, créations/modifications/suppressions, connexions, réinitialisations de mot de passe.

### `services.py`
`log_event(type, actor=…, obj=…, **details)` : l'unique fonction pour écrire dans le journal. Garde un libellé d'acteur même si l'utilisateur est supprimé plus tard (« système » pour les actions automatiques, l'identifiant d'un nœud pour ses actions).

### `mixins.py`
`AuditedModelViewSetMixin` : ajouté aux vues d'administration, il journalise automatiquement chaque création, modification et suppression. Pour la suppression, la ligne de journal est écrite avant, dans la même transaction, et annulée si la suppression échoue.

### `views.py`
`EventLogViewSet` : consultation du journal, réservée à l'admin, filtrable par type, acteur, objet et dates.

---

## 8. `backend/common/` et `backend/scripts/`

- **`common/dates.py`** : lit les paramètres `?from=&to=`. Une date seule (`2026-10-01`) est étendue à la journée entière (début pour `from`, fin pour `to`). Erreur 400 si le format est faux ou si `from` > `to`.
- **`common/pagination.py`** : pagination standard, 50 résultats par page (500 au maximum).
- **`scripts/simulate_node.py`** : simule un nœud sans carte (bibliothèque standard uniquement). Scénarios `normal`, `excursion`, `sensor`, `offline`, `full`. Sert à rejouer en quelques minutes un incident qui prendrait des heures.

## 9. Tests

- `conftest.py` : fixtures partagées (utilisateurs N1/N2/admin, frigo, nœud, client API, faux serveur ntfy), hachage MD5 pour accélérer les tests, remise à zéro du cache entre les tests.
- `*/tests.py`, `*/test_api.py`, `incidents/test_engine.py` : tests du modèle, de l'API et du moteur (ouverture, escalade, reprise, fin, notification de fin unique…). Le temps est figé avec `freezegun` pour les cas dépendant de l'heure.
- Lancement : `cd backend && pytest`. Qualité du code : `ruff check .`.

---

## 10. `firmware/` — le nœud ESP8266

### `cold_chain_node/cold_chain_node.ino`
| Fonction | Rôle |
| --- | --- |
| `ledOn`, `ledOff`, `blink` | Pilotent la LED intégrée (active à l'état bas) : 1 clignotement = envoi réussi, 5 = échec |
| `ensureWifi` | Se connecte au Wi-Fi si ce n'est pas déjà fait, abandonne après 30 s ; le cycle suivant réessaie |
| `isHttps`, `syncClock` | En HTTPS, synchronise l'horloge par NTP (nécessaire pour valider le certificat) |
| `readSensor` | Lit le DHT jusqu'à 3 fois. Si tout échoue, renvoie `ok=false` |
| `buildPayload` | Fabrique le JSON à la main (sans ArduinoJson). Une lecture ratée est envoyée avec `sensor_ok:false` et des `null` |
| `postOnce` | Un POST : HTTPS vérifié avec les racines de `root_ca.h`, ou HTTP simple en local ; ajoute l'en-tête `X-Device-Key` |
| `sendMeasurement` | Jusqu'à 3 nouvelles tentatives en cas d'erreur réseau ou 5xx, **aucune** sur un 4xx (clé fausse, nœud non lié : réessayer ne servirait à rien) |
| `measureAndSend` | Lit, envoie, fait clignoter la LED |
| `setup` | Initialise la série (115200 bauds), le capteur, le Wi-Fi, l'heure |
| `loop` | Déclenche un cycle toutes les `MEASUREMENT_INTERVAL_MS`. La soustraction non signée continue de fonctionner quand `millis()` repasse à zéro (~49 jours) |

### `config.h`
Réglages à la compilation : type de capteur (`DHT11`), broche (`D1`), `DEMO_MODE` (30 s au lieu de 20 min), nombre de tentatives, délais, `TLS_INSECURE` (à laisser à 0). **Toute modification demande un nouveau téléversement.**

### `root_ca.h`
Certificats racines Let's Encrypt (ISRG Root X1 et X2) pour vérifier le serveur en HTTPS.

### `secrets.example.h`
Modèle à copier en `secrets.h` : nom et mot de passe du Wi-Fi, `SERVER_URL`, `DEVICE_ID`, `DEVICE_KEY`. Le vrai `secrets.h` est ignoré par Git.

### `examples/`
`Example-01` lit le DHT et l'affiche ; `Example-02` est l'exemple d'envoi simple de départ.

---

## 11. `deploy/` et fichiers racine

- **`deploy/pythonanywhere_wsgi.py`** : à coller dans le fichier WSGI de l'onglet Web de PythonAnywhere (remplacer `USERNAME`). Ajoute `backend/` au chemin Python, indique `config.settings` et expose l'application.
- **`docs/deploiement-pythonanywhere.md`** : guide pas à pas du déploiement.
- **`.gitignore`** : exclut `.env`, `secrets.h`, les bases `*.sqlite3`, les sauvegardes, `node_modules` et le build.

## 12. Parcours complet d'une mesure

1. Le nœud lit le DHT, construit le JSON et fait `POST /api/measurements/` avec sa clé.
2. `DeviceKeyAuthentication` vérifie la clé ; `MeasurementIngestSerializer` valide les valeurs.
3. `record_measurement` enregistre la mesure, met à jour le nœud, puis appelle `engine.on_measurement` : ouverture, mise à jour ou fin d'un incident.
4. Chaque minute, cron-job.org appelle `/api/engine/tick/` : `engine.tick` détecte les nœuds muets, relance, escalade et envoie les notifications ; `daily_backup_if_due` fait la sauvegarde du jour.
5. L'utilisateur reçoit la notification ntfy ou l'e-mail, touche **« Je prends en charge »** : `AckLinkView.post` appelle `services.acknowledge`.
6. Quand la température revient dans la plage, l'incident se termine et « retour à la normale » est envoyé. Un N2 ou l'admin le clôture avec un commentaire.
7. Chaque étape est écrite dans `EventLog`.
