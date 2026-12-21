# CLAUDE.md — Network Supervisor

Système de supervision et d'alerting réseau orienté équipements UISP/Ubiquiti.
Développé d'abord sur maquette de simulation, puis déployé sur serveur physique en production.

## Contexte métier

L'entreprise n'a pas de visibilité en temps réel sur son réseau. Ce système doit détecter
proactivement les pannes, dégradations et anomalies d'alimentation, et alerter l'équipe.

## Topologie de simulation (maquette)

```
PC local / Serveur → (RJ45) → UISP Switch → (RJ45) → LTU Rocket
                                                            ↕ (Lien radio)
                             → (RJ45) → UISP Power     LTU LR
```

Équipements cibles : LTU Rocket, LTU LR, UISP Switch, UISP Power.

## Stack technique

| Couche | Technologie |
|---|---|
| Backend | Python 3.12, FastAPI, SQLAlchemy async |
| Frontend | Next.js (React, Tailwind CSS) |
| Base de données | PostgreSQL 16 |
| Migrations | Alembic (mode async, asyncpg) |
| Scheduler | APScheduler (AsyncIOScheduler) |
| Réseau | pysnmp-lextudio, paramiko, httpx |
| Infra | Docker Compose (3 containers) |
| Qualité | Ruff, pre-commit |

## Architecture du backend

```
backend/app/
├── main.py                  # App factory + lifespan (démarrage scheduler)
├── core/
│   ├── config.py            # Settings via pydantic-settings + computed fields
│   ├── logging.py           # Logging structuré vers stdout
│   ├── exceptions.py        # AppException + handlers globaux
│   ├── alert_constants.py   # Source unique de vérité : Severity, AlertChannel, alert_type keys (20 types)
│   └── permissions.py       # **Catalogue des DROITS** — source unique de vérité des clés de permission (même rôle qu'`alert_constants` pour les alert_type). Chaque entrée porte un libellé, une description et sa NATURE : `page` (voir une interface) ou `action` (poser un geste) — la distinction rend possible le cas qui justifie tout le système : voir la page FAI **sans** pouvoir couper un abonné. ⚠️ **Ajouter une clé ici suffit** à la rendre cochable dans `/admin` (pas de migration, pas de code frontend). ⚠️ Une clé ne se **renomme jamais** à la légère : elle est persistée dans `profiles.permissions`, la renommer retire le droit à tous les profils qui la portaient **sans le moindre message**. ⚠️ Le profil Administrateur ne consomme PAS ce catalogue (il détient tout par construction) — sinon la première permission qu'on oublierait de lui re-cocher pourrait être celle qui ouvre l'administration
├── api/
│   ├── router.py            # Montage des routers avec prefix /api/v1 + auth API key
│   ├── deps.py              # verify_api_key (header X-API-Key) + `require_permission(*clés)` = le **contrôle de droits par profil**, posé PAR ROUTE. ⚠️ Une authentification par CLÉ passe outre (identité de machine, sans profil — les 5 clés cloisonnées le sont déjà par leur router) : le drapeau `auth_via_api_key` est posé par chaque dépendance cloisonnée et lu AVANT de chercher un profil, sinon `POST /fai/block` répondrait 401 au système de paiement. La session est résolue **une seule fois par requête** (`_resolve_session_user`, mémoïsé sur `request.state`)
│   └── endpoints/
│       ├── health.py              # GET /health (public — test DB inclus)
│       ├── devices.py             # CRUD + diagnostics SSH/ping sur /devices
│       ├── incidents.py           # GET/PATCH /incidents
│       ├── system.py              # GET/POST /system (infos système, /system/test-whatsapp)
│       └── uisp.py                # POST /uisp/sync (import infra depuis le contrôleur UISP, ?dry_run=true pour prévisualiser)
├── models/                  # SQLAlchemy ORM (Base avec id, created_at, updated_at)
│   ├── device.py            # Équipements supervisés (+ parent_id hiérarchie, policy_overrides JSON, **`uplink_switch_id`/`uplink_switch_port`/`uplink_detected_at`** = sur quel port de switch l'équipement est physiquement câblé, auto-détecté depuis la FDB du switch, jamais saisi à la main ; les deux NULL = câblage inconnu ⇒ port non surveillé)
│   ├── device_metric.py     # Métriques time-series
│   ├── incident.py          # Incidents (open/acknowledged/resolved)
│   ├── alert_state.py       # Compteurs d'anti-flapping persistés en DB (survit aux redémarrages)
│   ├── lr_metric_sample.py # Historique des COURBES de la fiche équipement en buckets (largeur `LR_METRIC_HISTORY_BUCKET_SECONDS`, défaut 60 s ; 1 ligne/(device_id, **metric_name**, bucket_start), avg/min/max/sample_count). Une courbe par métrique (latence, capacité du lien, capacités DL/UL, débits DL/UL). Table DÉDIÉE et pas `device_metrics` : empiler les polls ferait ~1M lignes/jour (cf. l'épisode de bloat) — le bucket ramène à 1440 lignes/jour/(device, métrique) à 60 s. **Le coût est ∝ au nombre de métriques de `GRAPH_METRICS`**
│   ├── manual_alert.py      # **Bandeau d'anomalies à ACQUITTER À LA MAIN** (haut du dashboard). 1 ligne = une détection d'un des 3 `MANUAL_ACK_ALERT_TYPES`, posée à l'ouverture de l'incident, qui ne part QUE sur clic « Résoudre ». ⚠️ Table DÉDIÉE et pas une lecture de `incidents` : un incident non-disponibilité est **hard-delete** à sa résolution automatique — un bandeau bâti dessus verrait la ligne s'évaporer dès le retour à la normale, sans que personne ait cliqué. Aucune FK vers `incidents` (la ligne visée n'existe généralement plus) ; titre/description **copiés**. Lignes acquittées **conservées** (qui a pris acte de quoi). Voir **Bandeau d'anomalies à acquitter**
│   ├── profile.py           # **Profil d'accès** : un nom + les clés cochées du catalogue (`permissions` JSON). `is_system=True` = le profil **Administrateur**, posé par la migration, ni renommable ni supprimable ni éditable — il détient tout PAR CONSTRUCTION, sans lire sa colonne. ⚠️ JSON et pas table d'association : la liste des clés possibles est définie par le CODE, une jointure n'apporterait ni intégrité réelle ni requête utile (même raisonnement que `devices.policy_overrides`). Rattaché à `users.profile_id` (**un seul** profil par compte, FK `ON DELETE RESTRICT`)
│   ├── power_status_log.py  # Relevés UISP Power (voltage, current, power)
│   └── site_link.py         # **Câblage INTER-SITES** (backhauls), rapatrié 1×/jour depuis les data-links UISP. 1 ligne = 1 **lien physique** (2 radios entre les mêmes sites = 2 lignes ; le regroupement par paire est fait à la lecture). Porte les **MAC** des deux bouts (c'est par elles que la lecture rejoint notre inventaire) + les noms UISP (une extrémité peut ne pas être supervisée : le switch UniFi du HQ porte les 3 liaisons fibre de la racine). ⚠️ **La SANTÉ n'y est PAS** : statut/capacité/potentiel sont relus en direct à l'affichage — les figer ici afficherait l'état d'hier
├── schemas/                 # Pydantic — validation I/O API
│   ├── device.py
│   └── incident.py
├── services/
│   ├── device_service.py           # CRUD devices
│   ├── poller.py                   # Ping ICMP async (asyncio subprocess)
│   ├── incident_service.py         # Création/résolution/déduplication d'incidents
│   ├── notification_service.py     # Dispatch des notifications — **WhatsApp (Ultramsg) est l'UNIQUE transport** (l'envoi d'email a été retiré du projet). _deliver / digest / security routent vers WhatsApp. **Liste blanche `WHATSAPP_ALERT_TYPES`** (chokepoint dans `_dispatch`) : seules 5 anomalies sont poussées, tout le reste ouvre l'incident en DB mais n'est notifié nulle part
│   ├── whatsapp_service.py         # Envoi WhatsApp via Ultramsg (POST /{instance}/messages/chat → groupe WHATSAPP_GROUP_ID). httpx async, jamais raise (False sur échec)
│   ├── snmp_service.py             # SNMP : LTU radio (ath0/eth0) + Switch (ports 1..N) + `resolve_mac_ports` (FDB BRIDGE-MIB : sur quel port une MAC connue est apprise)
│   ├── switch_port_service.py      # **Quel équipement supervisé sur quel port de switch** — détecté, jamais saisi à la main. Source PRIMAIRE = les **data-links du contrôleur UISP** (`detect_from_uisp`) : nos switches n'exposent **pas** BRIDGE-MIB et n'émettent **pas** de LLDP (vérifié terrain), mais UISP connaît le câblage. La FDB SNMP (`detect_all`) ne reste qu'en fallback pour un switch qu'UISP ne couvre pas. C'est ce qui rend les règles `switch_port_down`/`switch_port_speed_low` opérantes : elles étaient gated sur `rocket_port_index`, colonne qu'AUCUN code ne renseignait (NULL partout → aucune alerte de port n'a jamais pu partir sur aucun switch). Écrit `devices.uplink_switch_id/_port`. Voir **Surveillance des ports de switch**
│   ├── profile_service.py          # **Droits d'accès** : `effective_permissions`/`has_permission` (le chemin chaud, lu à chaque requête authentifiée) + l'administration des profils et des comptes. ⚠️ **Les garde-fous d'auto-verrouillage vivent ICI** et pas dans les endpoints : profil système intouchable, dernier administrateur ACTIF ni supprimable ni désactivable ni rétrogradable, profil encore porté non supprimable, et un admin ne peut pas se retirer à LUI-MÊME l'administration. Un second chemin d'écriture qui les contournerait ne serait vu par aucun test d'API. ⚠️ Un compte **sans profil** n'a AUCUN droit, jamais tous — le sens sûr
│   ├── uisp_power_service.py       # API REST UISP Power (voltage, current, batterie)
│   ├── ltu_api_service.py          # API HTTP LTU Rocket (signal, CCQ, CINR, CPE peers)
│   ├── uisp_assignment_service.py  # **Association équipement ↔ client CRM** : reçoit une MAC + un id CRM, rien d'autre (transposition du formulaire UISP « unknown → choisir le client »). Pose la clé d'abord si l'équipement est absent du contrôleur. ⚠️ Le **site** est une plomberie INTERNE jamais exposée : UISP rattache à un site, et c'est le site qui porte `ucrm.client.id` — la traduction id CRM → site est notre travail. **Seul chemin d'ÉCRITURE vers le contrôleur** (token API en écriture requis, sinon 403)
│   ├── uisp_enrollment_service.py  # Enrôlement UISP d'un CPE : pose la clé du contrôleur par SSH (unitaire + lot sur la liste « absents de UISP »), garde-fou MAC, concurrence SSH bornée, écrit `lrs.uisp_enrolled_at`. **Aucun enforcement** (un enrôlement est ponctuel — le rejouer dé-enrôlerait). Voir **Enrôlement UISP**
│   ├── ssh_service.py              # SSH via paramiko : check_ssh_access, ping_targets_via_ssh, set_lan_interface, set_whatsapp_only, **set_uisp_key** (enrôlement UISP), garde-fou _collect_forbidden_ifaces, fallback de mot de passe (_open_transport essaie LR_FALLBACK_SSH_PASSWORDS sur AuthenticationException, retourne le mdp utilisé → promu sur le LR)
│   ├── client_block_service.py     # Blocage client 2 modes (full / whatsapp_only) + enforcement
│   ├── alert_engine.py             # Orchestrateur : évalue règles, gère AlertState, ouvre/résout incidents
│   ├── alert_rules.py              # Règles d'alerte pure Python (sans DB) — 10+ règles
│   ├── alert_formatter.py          # Formatage messages WhatsApp/log par type d'alerte. `_DESCRIPTION_ALERT_TYPES` = les types dont la **description** est rendue en ligne supplémentaire, parce qu'elle porte le seul contenu actionnable : batteries UISP Power (charge % + autonomie) et **ports de switch** (quels ports, et quel équipement au bout — les champs structurés ne nomment que le switch, inutile sur une unité 24 ports)
│   ├── alert_policy.py             # Registre interne : politique (canal/groupable/recovery/immédiat) par alert_type — plus exposé en API
│   ├── manual_alert_service.py     # **Bandeau à acquitter à la main** : `record_detection` (appelé par `incident_service.open_incident`, uniquement sous `is_new=True`), `list_pending`, `acknowledge`. Ne touche à AUCUN incident — acquitter n'en résout aucun, et une résolution n'efface aucune ligne. Voir **Bandeau d'anomalies à acquitter**
│   ├── digest_service.py           # Regroupement des warnings en digest 15 min
│   ├── lr_metric_history_service.py # Historique des courbes de la fiche (table `lr_metric_samples`). **`GRAPH_METRICS`** = l'allowlist des métriques traçables (latence, `total_capacity_mbps`, `link_potential_pct`, `dl_capacity_mbps`, `ul_capacity_mbps`, `dl_throughput_mbps`, `ul_throughput_mbps`, `link_occupancy_pct` = l'**occupation** d'un backhaul AF60) avec label/unité/seuil — **ajouter une clé ici suffit à rendre une métrique traçable** (pas de migration, pas de table). Le seuil peut être une chaîne (seuil unique) ou un **dict par famille radio** (`link_potential_pct` : 50 % LTU / 40 % airMAX) résolu par `threshold_setting_for(spec, device)`, qui réutilise `alert_rules._AIRMAX_LR_VARIANTS` — **importé, jamais recopié** : la ligne tracée doit être celle qui déclenche l'alerte. **ÉCRITURE** : `record_sample` est appelé depuis `persist_device_metrics` (le chokepoint de TOUS les polls → couvre sonde SSH, airOS, fan-out LTU, wstalist M5 d'un coup) et replie la valeur dans un **bucket** (60 s par défaut) par upsert (moyenne glissante recalculée EN SQL + `least`/`greatest` sur min/max). **LECTURE** : `get_history` sert 24h à la résolution native et re-binne les fenêtres larges via `date_bin` (moyenne **pondérée par `sample_count`**). `available_metrics` = les courbes que CE device possède (onglets de la modale). **Trous NON comblés** : un bucket sans relevé est absent, jamais ramené à 0
│   ├── uisp_service.py             # Client REST contrôleur UISP/UNMS (login → token, GET /devices) — read-only
│   ├── uisp_sync_service.py        # Import auto depuis UISP : INFRA (classify→upsert name/IP/site, creds par convention à la CRÉATION, **jamais de delete**) + STATIONS clientes via sync_uisp_stations (LR abonnés dans `lrs`, colonnes uisp_* mode/statut, identité MAC, gated UISP_STATION_SYNC_ENABLED). ⚠️ **Le sync des STATIONS SUPPRIME** pour rester synchro avec UISP : un LR **issu de UISP** (`uisp_synced_at` renseigné) dont la MAC a disparu du roster = déprovisionné dans UISP → `session.delete` (cascade). Un client **découvert par radio seul** (`uisp_synced_at` NULL) n'est JAMAIS supprimé (propriété de discovery_service). **Garde-fou** : pass de suppression sautée si le roster revient VIDE (échec de fetch — ne jamais prendre un payload vide pour « tout le monde déprovisionné »). ⚠️ **La RECLASSIFICATION va dans LES DEUX SENS** (`_demote_reclassified_stations`, en tête du sync infra) — voir **Un équipement d'infra redevenu abonné**
│   ├── netflow_service.py          # Collecteur NetFlow (asyncio UDP) : décode v1/v5/v9/IPFIX (lib `netflow`). Attribue chaque flux à son **extrémité PUBLIQUE** (source en download, destination en upload ; l'extrémité INTERNE = client/WAN défini par NETFLOW_INTERNAL_PREFIXES), résout l'ASN (asn_service), agrège en mémoire par (asn, opérateur) avec **down_bytes/up_bytes** et flush dans `traffic_dest_stats`. Process long dédié (RUN_MODE=collector), PAS un job APScheduler
│   ├── asn_service.py              # IP → (ASN, opérateur). PRIMAIRE : datasets BGP **iptoasn.com** (`ip2asn-v4/v6.tsv.gz`, sorted arrays + bisect, bien plus complets que GeoLite2 pour la longue traîne). FALLBACK : MaxMind GeoLite2-ASN (.mmdb). + map statique de labels CDN. Lazy load ; aucune source = tout sous "Indéterminé"
│   ├── site_map_service.py        # **Cartographie imprimable** des sites (export Word). Compose pastilles/backhauls/noms sur un fond de carte **EMBARQUÉ** (`data/maps/*.jpg` + `bounds.json`, régénérés par `scripts/build_site_map_basemaps.py`) — rien n'est téléchargé à l'export : le serveur de prod n'a pas d'accès Internet sortant garanti. ⚠️ Cadrage **figé** en contrepartie : un site hors fenêtre (ou sans coordonnées) est **NOMMÉ** en fin de document, jamais escamoté. ⚠️ **VERT = en service** (Nouakchott, lu dans la topologie à chaque appel) / **ROUGE = extension PROGRAMMÉE** (constante `_PLANNED` : 2 à NKC, 3 à NDB, 2 à Rosso) — jamais écrites en base, sinon elles seraient pinguées et alerteraient comme injoignables. Voir **Cartographie des sites en Word**
│   └── traffic_service.py          # 2 roll-ups : `get_top_destinations` (VOLUME down/up/total par ASN sur 24h/7j/30j) + `get_throughput` (DÉBIT Gb/s = bytes÷bucket s, dernier bucket, descendant/montant + part). Alimente /traffic
├── tasks/
│   ├── scheduler.py         # Init APScheduler, start/stop lifecycle
│   ├── runner.py            # Entrée du container scheduler standalone (RUN_MODE=scheduler)
│   ├── collector_runner.py # Entrée du container NetFlow collecteur (RUN_MODE=collector) : lance netflow_service.run_collector, gate NETFLOW_COLLECTOR_ENABLED (idle si off)
│   └── jobs.py              # jobs planifiés (voir tableau ci-dessous)
├── db/
│   ├── base.py              # DeclarativeBase avec id/created_at/updated_at
│   └── session.py           # Engine async + get_db() + async_session_factory()
└── utils/                   # Helpers partagés
```

## Patterns clés — à respecter

- **Async partout** : FastAPI + SQLAlchemy async + asyncpg. Ne pas introduire de code synchrone dans les endpoints ou services.
- **Service layer** : la logique métier va dans `services/`, jamais directement dans les endpoints.
- **Dependency injection** : sessions DB via `Depends(get_db)` dans les endpoints, `async_session_factory()` context manager dans les jobs scheduler.
- **Pydantic validation** : tout I/O API passe par des schemas dans `schemas/`.
- **Config via env** : toutes les variables de config dans `.env`, lues par `Settings` (pydantic-settings). `database_url` est un `@computed_field` construit depuis les `POSTGRES_*` vars.
- **Alembic async** : migrations via `async_engine_from_config` avec asyncpg. Créer une migration après chaque changement de modèle.
- **Scheduler lifecycle** : lié au lifespan FastAPI en dev (un seul container). En prod, le scheduler tourne dans un **container dédié** (`RUN_MODE=scheduler`, entrée `app/tasks/runner.py`) et le `backend` a `SCHEDULER_ENABLED=false` → uvicorn peut scaler à plusieurs workers sans dupliquer les jobs.
- **alert_constants.py** : source unique de vérité pour les `alert_type` strings. Ne jamais redéfinir ces constantes dans d'autres modules.
- **AlertState** : les compteurs anti-flapping sont persistés en DB (pas in-memory) pour survivre aux redémarrages, sauf les compteurs de ping qui restent in-memory (`_failure_counts` dans jobs.py).
- **Authentification** : toutes les routes sauf `/health` sont protégées par `verify_api_key` (header `X-API-Key`).

## Variables d'environnement importantes

> Les **credentials des équipements** (LTU Rocket, LTU LR SSH, UISP Power) ne
> sont **pas** dans le `.env` : ils sont stockés par device dans la table
> `devices` (colonnes `ssh_username`, `ssh_password`, `ssh_port`,
> `uisp_power_username`, `uisp_power_password`, `uisp_power_port`).
> Configuration via `PUT /api/v1/devices/{id}` ou le formulaire UI.
>
> **Fallback de mot de passe SSH** : `LR_FALLBACK_SSH_PASSWORDS` (env, CSV) liste
> les anciens mots de passe essayés quand le `ssh_password` du LR échoue en auth.
> Quand un fallback réussit, le `ssh_password` du LR est mis à jour avec le mot
> de passe qui marche (auto-réparation, log INFO). S'applique à toutes les
> opérations SSH sur LR (sonde transit, ping, blocage client, topologie,
> découverte LAN, diagnostics check-ssh/check-ping).

| Variable | Rôle |
|---|---|
| `APP_ENV` | `development` (reload) ou `production` (workers, pas de reload) |
| `RUN_MODE` | `api` (défaut — uvicorn + migrations) ou `scheduler` (process scheduler standalone, voir `app/tasks/runner.py`). Utilisé par le container `scheduler` en prod. |
| `UVICORN_WORKERS` | Nombre de workers uvicorn en prod (défaut 1). Ne dépasser 1 **que** si le scheduler tourne dans son container dédié (`SCHEDULER_ENABLED=false` côté backend), sinon les jobs s'exécutent N fois. |
| `POSTGRES_HOST` | Hôte PostgreSQL |
| `POSTGRES_PORT` | Port PostgreSQL (défaut 5432) |
| `POSTGRES_USER` | Utilisateur DB |
| `POSTGRES_PASSWORD` | Mot de passe DB |
| `POSTGRES_DB` | Nom de la base |
| `SCHEDULER_ENABLED` | Active/désactive APScheduler |
| `DEBUG` | Mode debug SQLAlchemy |
| `LOG_LEVEL` | Niveau de log (INFO, DEBUG, WARNING) |
| `API_KEY` | **Clé MAÎTRESSE** (header `X-API-Key`) — ouvre toute l'API. C'est l'auth d'origine, machine-à-machine, conçue quand il n'y avait qu'un seul appelant : nous. ⚠️ **Le dashboard ne s'en sert PAS** : son proxy (`app/api/proxy/[...path]/route.ts`) authentifie **par cookie de session** et refuse les en-têtes d'auth venus du navigateur — c'est pourquoi `API_KEY` n'est **plus** passée au conteneur frontend (retirée le 2026-09-10 ; le commentaire de `lib/api.ts` qui prétendait l'inverse était périmé). Ne restent que les appels **directs** à `/api/v1/` par l'outillage d'exploitation. **Un tiers ne doit jamais la recevoir** : c'est à ça que servent les 5 clés cloisonnées. ⚠️ **Chaque usage est journalisé en WARNING** (`master API_KEY used on <méthode> <chemin> from <ip>`, `_log_master_key_use` dans `deps.py` — chemin seul, jamais la clé ni la query string) : sans ça « qui en dépend encore ? » est sans réponse, `log_format main` de nginx n'enregistrant aucun en-tête — et la **rotation décidée le 2026-08-11 reste inexécutable**. `dc logs backend \| grep "master API_KEY"` avant de tourner. Verrouillé par `tests/test_master_key_audit.py` |
| `LR_FALLBACK_SSH_PASSWORDS` | Mots de passe SSH de fallback pour les LR (CSV) essayés quand le `ssh_password` stocké échoue ; le mdp qui marche est promu sur le LR. Défaut `A2HQ@4321` |
| `MANAGEMENT_IP_CIDRS` | **Allowlist du plan d'adressage de management** (CSV de CIDR, défaut `10.135.0.0/16`). La découverte n'écrit `devices.ip_address` que si l'IP annoncée y appartient. Une radio annonce AUSSI son LAN (`192.168.10.1`, `192.168.1.20`, `172.16.0.1` = valeurs d'usine airOS), une APIPA `169.254.x` ou `0.0.0.0` : ces adresses sont les **mêmes sur des dizaines de CPE** alors que `ip_address` est **UNIQUE** → chaque écriture **volait** la ligne du détenteur précédent (`_release_ip_if_held` le laisse sans IP et en `status="unknown"`, donc hors du sweep de ping). Un CPE éteignait ainsi un **autre** client sain. Vide = filtre désactivé. `discovery_service.is_management_ip` / `pick_management_ip` |
| `OUT_OF_SUPERVISION_DAYS` | Seuil « **hors supervision** » pour un LR (défaut **60** j ≈ 2 mois depuis le 2026-09-22, 7 j avant — à 7 j une antenne éteinte une semaine sortait déjà des accès actifs). Un LR **sans IP** est hors du `_ping_sweep` (qui filtre `ip_address IS NOT NULL`) → plus rien ne mesure son état ; si en plus **UISP** ne l'a pas vu depuis ce délai (`uisp_last_seen` nul = silence), **les deux sources se taisent** : ni panne constatée, ni accès actif. Exclu du décompte « Accès actif » de `/access` + badge ambre **HORS SUPERVISION** (au lieu du rouge « INCONNU », lu à tort comme une panne — 124 lignes sur ~1000 en prod le 2026-07-22). **Aucune suppression** : la découverte les récupère seules dès qu'un AP les rapporte avec une IP du plan. Règle écrite 2× : `schemas/device.is_out_of_supervision` (fiche) et `fn_access_clients` (SQL, migration `cc3d4e5f6a7b`) — les garder d'accord |
| `IP_CLEANUP_ENABLED` / `IP_CLEANUP_INTERVAL_HOURS` / `IP_CLEANUP_RADIO_HOURS` | Nettoyage périodique (défaut **12 h**) des IP de LR que **plus aucune source ne confirme** (`ip_hygiene_service`, job `unverified_ip_cleanup`, groupe **fast**) : IP retirée + `status='unknown'`. ⚠️ C'est un **FILET** — la protection réelle contre une action sur le mauvais abonné est le **contrôle d'identité MAC** avant chaque blocage (voir ci-dessous). Rien n'est supprimé : la découverte rend son IP à la ligne dès qu'un AP la rapporte. Script équivalent à la demande : `scripts/clear_unverified_ips.py` (dry-run par défaut) |
| `UISP_IP_TRUST_HOURS` | Fenêtre de confiance de l'IP annoncée par UISP pour une station qu'il ne voit pas en ligne (défaut **24 h**). Une **fenêtre**, pas un booléen `active` : une panne d'1 h ne périme pas un bail DHCP, 3 semaines si |
| `SWITCH_SNMP_INTERVAL_SECONDS` | Intervalle du poll SNMP des **switches** (défaut 60 s), séparé de `SNMP_INTERVAL_SECONDS` qui ne concerne plus que les radios. Voir `switch_snmp_poll_job` |
| `SNMP_DEFAULT_COMMUNITY` | Community SNMP par défaut (ex: public) |
| `SNMP_PORT` | Port SNMP (défaut 161) |
| `SNMP_TIMEOUT` | Timeout SNMP en secondes |
| `SWITCH_MAX_PORTS` | **Fenêtre de scan SNMP** du switch, pas son nombre de ports : `collect_switch_port_metrics` lit les ifIndex `1..max_ports` et **rien au-delà n'est mesuré** — un port hors fenêtre est invisible même quand il tombe. **Défaut 30** depuis le 2026-07-30 (migration `f7b5396b55ea`, relève tous les switches existants, jamais à la baisse) : couvre les 24 RJ45 **+ les 4 cages SFP+** d'un `UISP-S-Pro` (ifIndex 1..28) avec un peu de marge. Avant, à 16, des ports réels n'étaient pas mesurés (PK1 porte un AF60 sur le port 18 ; le SFP fibre de CT1/ARF1 est à l'index 25 et avait dû être exposé à la main par migration). ⚠️ **Élargir la fenêtre ne crée AUCUNE alerte** : les règles n'évaluent que les ports de `watched_ports` + `rocket_port_index`, jamais « tous les ports scannés ». Aussi **relevé automatiquement** si la détection prouve qu'un équipement supervisé est au-delà (plafond 64, = celui du formulaire) |
| `SWITCH_ROCKET_PORT_INDEX` | Index du port switch connecté au Rocket (0 = désactivé). ⚠️ **Override manuel** : la désignation normale est **auto-détectée** (voir `SWITCH_PORT_MAPPING_ENABLED`). Renseigné automatiquement quand la détection ne trouve qu'**un seul** Rocket derrière le switch ; jamais écrasé s'il a été saisi |
| `SWITCH_PORT_MIN_SPEED_MBPS` | Vitesse minimale attendue sur un port surveillé (défaut 1000 Mbps) |
| `SWITCH_PORT_MAPPING_ENABLED` / `SWITCH_PORT_MAPPING_INTERVAL_MINUTES` | Détection automatique de **quel équipement est câblé sur quel port** (`switch_port_mapping_job`, défaut activé, 60 min). Sans elle, la surveillance des ports ne couvre que `rocket_port_index` — c.-à-d. **rien**, puisque rien ne le renseignait. Voir **Surveillance des ports de switch** |
| `LR_LATENCY_TARGET` | Cible du ping LR → Internet (défaut `8.8.8.8`). Sert à la fois à la détection de transit et à la mesure de latence |
| `LR_LATENCY_PING_COUNT` | Nombre de pings utilisés pour la moyenne RTT (défaut 5) |
| `LR_LATENCY_CRITICAL_MS` | Seuil critique de latence LR → Internet en ms (défaut 100 ; incident critique si avg ≥ seuil) |
| `LR_LATENCY_FAILURE_THRESHOLD` | Cycles consécutifs ≥ seuil avant ouverture de `lr_latency_high` (défaut 3 ≈ 3 min) |
| `LR_LATENCY_INTERVAL` | Intervalle de la sonde LR → Internet (secondes, défaut 60) |
| `TRANSIT_PROBE_THRESHOLD` | Cycles consécutifs sans transit avant ouverture de `lr_no_transit` (défaut 2) |
| `SLACK_WEBHOOK_URL` | Webhook Slack pour les notifications |
| `WEBHOOK_URL` | Webhook générique (JSON POST) |
| `WHATSAPP_ENABLED` | Active le canal WhatsApp (Ultramsg) — **unique transport d'alerting** (l'envoi d'email a été retiré du projet) (défaut `false`) |
| `WHATSAPP_BASE_URL` | URL de base Ultramsg (défaut `https://api.ultramsg.com`) |
| `WHATSAPP_INSTANCE_ID` | Id d'instance Ultramsg (ex. `instance12345`) |
| `WHATSAPP_TOKEN` | Token de l'instance Ultramsg |
| `WHATSAPP_GROUP_ID` | Id du **groupe** WhatsApp destinataire (forme `1203630xxxxxxx@g.us`) |
| `CLIENT_BROADCAST_DELAY_SECONDS` / `CLIENT_BROADCAST_INTERVAL_SECONDS` | **Message WhatsApp aux clients** (page `/broadcast`) : écart entre deux messages (défaut **4 s** ≈ 1 h pour 800 clients) et cadence du `client_broadcast_job` (défaut 60 s ; chaque passage envoie pendant intervalle − 10 s). ⚠️ L'écart protège le **numéro de l'entreprise**, qui porte aussi les alertes : WhatsApp bannit un numéro qui écrit en rafale à des centaines de destinataires — ne pas descendre sous 2-3 s. N'exige que `WHATSAPP_INSTANCE_ID` + `WHATSAPP_TOKEN` (`whatsapp_direct_available`), ni `WHATSAPP_ENABLED` ni le groupe : couper les alertes ne coupe pas ce canal |
| `CLIENT_BROADCAST_ENABLED` | **Interrupteur du Message aux clients** (défaut `true`). `false` = service **arrêté temporairement** : bandeau sur `/broadcast`, formulaire et « Renvoyer aux échecs » retirés, et **refus côté serveur** — création et relance répondent **503** (`BroadcastDisabledError`), le job n'envoie plus rien. ⚠️ Un envoi en cours est **SUSPENDU, pas annulé** : il reste `running`, ses destinataires `pending`, et repart de là à la réactivation. « Arrêter l'envoi » reste possible (il n'envoie rien). Changer la valeur = modifier le `.env` puis `dc up -d backend scheduler` (un `restart` ne relit pas le `.env`) |
| `WARNING_DIGEST_MINUTES` | Intervalle digest warnings (défaut 15 min) |
| `PING_DOWN_THRESHOLD` | Pings consécutifs échoués avant incident (défaut 3) |
| `SIGNAL_WARNING_DBM` | Seuil signal warning (défaut -75 dBm — un signal entre -75 et -80 = warning) |
| `SIGNAL_CRITICAL_DBM` | Seuil signal critical (défaut -80 dBm — strictement sous -80 = critique) |
| `SIGNAL_TOLERANCE_DBM` | Marge de tolérance signal — l'incident `signal_low` n'ouvre qu'à `seuil − tolérance` (défaut 0 dBm — strict ; mettre 2-5 si flapping autour du seuil) |
| `LR_LINK_POTENTIAL_MIN_PCT_LTU` | Plancher link_potential pour les LR LTU (défaut 50 %) |
| `LR_LINK_POTENTIAL_MIN_PCT_AIRMAX` | Plancher link_potential pour les LR airMAX/Litebeam (défaut 40 %) |
| `LR_TOTAL_CAPACITY_MIN_MBPS` | Plancher capacité totale du lien (défaut 60 Mbps) |
| `AF60_OCCUPANCY_WARNING_PCT` / `AF60_OCCUPANCY_CRITICAL_PCT` | Seuils de **saturation** d'un backhaul AF60 — occupation en **temps d'antenne** (`link_occupancy_pct`, défauts **75 %** / **90 %**) → `af60_link_saturated`. ⚠️ **Orthogonal à `AF60_TOTAL_CAPACITY_MIN_MBPS`** : celui-là dit que le tuyau a **rétréci**, ceux-ci qu'il est **plein**. ⚠️ Volontairement **bien sous 100 %** pour deux raisons indépendantes : l'ordonnanceur TDD ne peut pas donner tout le temps d'antenne à un seul sens (gardes, balises, minimum pour le sens opposé) — la saturation réelle arrive donc avant que la formule n'atteigne 100 — et sur un lien radio la latence se dégrade bien avant le remplissage. Réglables depuis la page **Seuils** (catégorie `p2p_link`). Voir **Occupation d'un backhaul AF60** |
| `AF60_OCCUPANCY_FAILURE_THRESHOLD` | Anti-flap de `af60_link_saturated` (défaut **3** → ouvre au 4e cycle consécutif, ~4 min). Les **deux** opérandes du ratio sont bruités : débit mesuré à ×1,7 d'amplitude entre deux relevés à 8 s, capacité quantifiée qui saute d'un cran de MCS. Une rafale ne doit jamais ouvrir |
| `LR_RX_RATE_CRITICAL_IDX_LTU` | LTU : critical strict si rate local/remote < ×6 (pas de warning) |
| `LR_RX_RATE_WARNING_IDX_AIRMAX` | airMAX : warning si rate local/remote < ×6 (défaut 6.0) |
| `LR_RX_RATE_CRITICAL_IDX_AIRMAX` | airMAX : critical si rate local/remote < ×4 (défaut 4.0) |
| `CCQ_WARN_PCT` | Seuil CCQ warning (défaut 75%) |
| `CCQ_CRIT_PCT` | Seuil CCQ critical (défaut 50%) |
| `CCQ_TOLERANCE_PCT` | Bande d'hystérésis CCQ DL+UL — ouvre à `seuil − tol`, résout au seuil nominal (défaut 5% ; 0 = strict) |
| `CINR_WARN_DB` | Seuil CINR warning (défaut 20 dB) |
| `CINR_CRIT_DB` | Seuil CINR critical (défaut 10 dB) |
| `CINR_TOLERANCE_DB` | Bande d'hystérésis CINR DL+UL — ouvre à `seuil − tol`, résout au seuil nominal (défaut 3 dB ; 0 = strict) |
| `BATTERY_INTERNAL_CRITICAL_PCT` | Seuil batterie **interne** (Li-Ion UPS) du UISP Power → `battery_internal_low` critique (défaut **50%**) |
| `BATTERY_EXTERNAL_CRITICAL_PCT` | Seuil batterie **externe** (banc plomb) du UISP Power → `battery_external_low` critique (défaut **30%**) |
| `BATTERY_WARNING_PCT` / `BATTERY_CRITICAL_PCT` | ⚠️ Legacy — plus utilisés (ancienne alerte batterie unique remplacée par interne/externe) |
| `FLAP_THRESHOLD_24H` | Coupures (incidents de dispo) au-delà desquelles un device est jugé instable → `device_flapping` (défaut 3) |
| `FLAP_WINDOW_HOURS` | Fenêtre glissante de comptage du flapping (défaut 24 h) |
| `FLAP_CHECK_INTERVAL_MINUTES` | Intervalle du `flap_detection_job` (défaut 10 min) |
| `NETWORK_HIGH_LATENCY_PCT` | % de clients (LR up) en latence élevée au-delà duquel `network_latency_aggregate_job` alerte sur WhatsApp (défaut 20) |
| `NETWORK_LATENCY_MIN_SAMPLE` | Taille d'échantillon minimale (LR avec relevé) avant d'évaluer la latence réseau (défaut 10) |
| `NETWORK_LATENCY_CHECK_INTERVAL_MINUTES` | Intervalle du `network_latency_aggregate_job` (défaut **1440 min = 24 h** — contrôle quotidien) |
| `ROCKET_SATURATION_REPORT_ENABLED` | Active le `rocket_saturation_report_job` (rapport PDF quotidien des Rockets saturés sur WhatsApp ; défaut `true`) |
| `ROCKET_SATURATION_REPORT_HOUR` | Heure quotidienne du `rocket_saturation_report_job` (défaut `7` = **07:00 UTC** ; Mauritanie GMT → 07:00 locale). Le job tourne aussi **1× au démarrage** du scheduler (déploiement) |
| `SITE_INFRA_MAX` | Nombre **max d'équipements infra par site** (défaut **14**). Compte les **Rockets + AF60 + PTP LiteBeam** (exclut switches, UISP Power et LR clients). Sert au `site_infra_report_job` et à la section « Capacité infra par site » de `/capacity` |
| `SITE_INFRA_REPORT_ENABLED` | Active le `site_infra_report_job` (rapport PDF quotidien capacité infra par site sur WhatsApp ; défaut `true`) |
| `SITE_INFRA_REPORT_HOUR` | Heure quotidienne du `site_infra_report_job` (défaut `7` = **07:00 UTC**). Le job tourne aussi **1× au démarrage** du scheduler (déploiement) |
| `CLIENT_BLOCK_ENFORCEMENT_ENABLED` | Active le job qui ré-applique le blocage client (défaut true) |
| `CLIENT_BLOCK_ENFORCE_INTERVAL` | Intervalle de ré-application du blocage client en secondes (défaut 120) |
| `CLIENT_BLOCK_DEFAULT_MODE` | Mode de blocage par défaut : `full` (coupure totale) ou `whatsapp_only` (défaut `full`) |
| `CLIENT_BLOCK_ROUTER_FALLBACK_AFTER_MINUTES` | **Relais du routeur sur une coupure plus reconfirmée** (défaut **30** min, `0` = désactivé, 2026-12-21). `desired_router_block` coupait par le routeur un client **jamais** coupé ou **abandonné** — pas un client coupé autrefois dont chaque SSH échoue depuis (cas `46799282-BOUDOUKAMARA` : port 22 ouvert, `timed out` / `No existing session` en boucle) : un reboot de son LR lui rendait l'accès sans que rien ne le recoupe. Au-delà de N min sans confirmation (`client_block_enforced_at`), le routeur le coupe ; un SSH réussi la rafraîchit et retire la règle. ⚠️ Cette pose est décidée **APRÈS** la tentative SSH (`_reconcile_router(defer_stale_block=True)` avant), sinon un LR qui répond de nouveau verrait la règle posée puis retirée dans le même cycle ; le différé ne **retire** jamais une règle déjà posée. Un LR instable bascule au plus une fois par fenêtre. Comme les deux autres cas : **DROP total**, un client `whatsapp_only` perd aussi WhatsApp (arbitrage 2026-07-22). Verrouillé par `tests/test_enforce_resilience.py` |
| `WHATSAPP_ALLOW_CIDRS` | Plages IPv4 laissées joignables en mode `whatsapp_only` (Meta AS32934, séparées par virgule) |
| `BLOCKED_DOMAINS_WHATSAPP_ONLY` | Domaines FB/IG/Messenger/Threads résolus en `0.0.0.0` par dnsmasq du LR en mode `whatsapp_only` (séparés par virgule) — neutralise le leak FB/IG via les IP Meta partagées |
| `UISP_SYNC_ENABLED` | Active le job d'import inventaire depuis le contrôleur UISP (défaut `false`) |
| `UISP_BASE_URL` | URL du contrôleur UISP (ex. `https://13.62.145.152`) |
| `UISP_API_TOKEN` | Token API UISP (préféré ; sinon `UISP_USERNAME`/`UISP_PASSWORD`) |
| `UISP_USERNAME` / `UISP_PASSWORD` | Login web UISP (fallback si pas de token) |
| `UISP_VERIFY_TLS` | Vérif TLS du contrôleur (défaut `false` — cert auto-signé) |
| `UISP_SYNC_HOUR` | Heure quotidienne du `uisp_sync_job` (défaut `7` = **07:00 UTC** ; la Mauritanie est GMT/UTC+0 → 07:00 locale). Le job tourne aussi **1× au démarrage** du scheduler (déploiement) |
| `UISP_REQUEST_TIMEOUT` | Timeout HTTP des appels UISP en s (défaut 30) |
| `TOPOLOGY_SYNC_ENABLED` / `TOPOLOGY_SYNC_HOUR` | Sync quotidien du **câblage** inter-sites (data-links UISP → table `site_links`), défaut `true` / `7` (= **07:30 UTC**, à `:30` pour ne pas se superposer au `uisp_sync` de la même heure). Tourne aussi **1× au démarrage** (sinon la page reste vide jusqu'au lendemain après un premier déploiement). ⚠️ Ne synchronise **que le câblage** : la santé des liaisons reste lue en direct. Groupe scheduler **heavy** |
| `TOPOLOGY_TRAFFIC_MIN_MBPS` | Débit (descendant + montant) au-dessus duquel une liaison inter-sites est jugée **écoulante** → verte sur `/topology` ; en dessous elle est debout mais **inerte** → jaune (défaut **0,1** Mb/s). Il ne s'agit pas de juger la charge mais de distinguer « ça passe » de « ça ne passe pas ». ⚠️ Une liaison **sans relevé** de débit (les liaisons fibre : un switch n'expose aucun débit en SNMP) reste **verte** — « pas mesuré » n'est pas « pas de trafic » |
| `TOPOLOGY_ROOT_SITE` | Site racine du graphe inter-sites de `/topology` (défaut `A2 HQ`). **Ne se déduit pas** : le lien Internet→HQ n'est pas un data-link, le contrôleur ignore quel site fait face à l'amont. Site absent du graphe ⇒ repli sur le site de plus haut degré, **annoncé** dans `root_source` (un repli silencieux se lirait comme une déduction) |
| `UISP_IGNORED_SITES` | Sites UISP à exclure du sync (ni créés ni màj). **Séparateur `;`** (les noms de sites contiennent des virgules, ex. `Bureau, A2`), insensible à la casse. Pour les sites bureautiques dont un switch LAN serait vu comme infra |
| `UISP_STATION_SYNC_ENABLED` | Active l'import des **stations clientes** (LR abonnés) depuis `GET /nms/api/v2.1/devices?role=station` dans la table `lrs`, sur le même `uisp_sync_job` (après l'infra). Apporte le **mode (routeur/bridge)** + le **statut « dernier état connu »** UISP de chaque client → `/access` reste complet/exact même quand un Rocket/LR est down. Écrit les colonnes `uisp_*`, **jamais** `topology_mode` ni l'état de blocage. ⚠️ **`rocket_id`/`location`/`ip_address` sont PARTAGÉS** avec `discovery_service` depuis le 2026-07-22, sous une règle d'arbitrage unique : **la source qui a vu la station le plus récemment gagne** (`_adopt_uisp_attribution`, compare `uisp_last_seen` à `last_discovered_at`). Raison : le rattachement radio lit la liste des stations d'un AP, donc ne corrige QUE les clients **allumés** — un client qui déménage puis tombe restait figé sur son ancien AP, son ancien site et son ancienne IP (morte → « hors ligne » pour toujours), alors que son propre `uisp_ap_name` portait déjà la bonne réponse. ⚠️ **L'AP se reprend, l'IP presque jamais** : pour une station **déconnectée**, l'IP annoncée par UISP n'est qu'un **dernier état connu** que le DHCP a pu réattribuer (au 1er passage réel, UISP a rendu `10.135.3.159` pour **trois** abonnés déconnectés). L'IP n'est donc reprise que si UISP voit la station **active** **ou** l'a vue depuis moins de **`UISP_IP_TRUST_HOURS`** (défaut 24 h — une **fenêtre**, pas un booléen : une panne d'1 h ne périme pas un bail DHCP, 3 semaines si), qu'elle est dans `MANAGEMENT_IP_CIDRS`, et qu'elle est **libre** — jamais volée à un autre détenteur (ni en base, ni à une station déjà servie dans le même passage : `claimed_ips`). Un conflit incrémente `ip_conflict` et laisse les deux lignes intactes : seul le radio voit le terrain. Identité = **MAC** (converge avec la découverte radio). AF60 (backhaul) exclus. Importe le **roster complet** (UISP ne retourne que les stations provisionnées). ⚠️ **SUPPRESSION pour rester synchro** : à la fin du passage, tout LR **déjà vu par UISP** (`uisp_synced_at` renseigné — colonne écrite nulle part ailleurs) dont la MAC n'est plus dans le roster est **déprovisionné dans UISP** → **`session.delete`** (cascade métriques/incidents/historique ; le journal FAI est un fichier par MAC, préservé). Supprimé **même si `client_blocked`** (déprovisionné = plus servi). Un client **découvert par radio seul** (`uisp_synced_at` NULL) n'est **jamais** supprimé (propriété de `discovery_service` — l'effacer déclencherait une recréation en boucle). **Garde-fou anti-catastrophe** : la passe de suppression est **entièrement sautée si le roster revient vide** (`fetch_devices` lève sur erreur transport, mais un payload vide/malformé serait sinon lu comme « tout le monde déprovisionné » et purgerait tout le parc). Défaut `false` |
| `UISP_ASSIGN_API_KEY` | **Clé API cloisonnée à la seule route `POST /uisp/assign`**, tenue par le système de paiement qui adopte les équipements installés. ⚠️ Raison d'être : `/uisp/assign` est servie sur la **VIP publique `.229`**, qui fronte l'**API ENTIÈRE** (contrairement au listener `.233`, restreint à `/fai`) — sans clé dédiée, faire consommer cette route par un tiers oblige à lui confier `API_KEY`, donc `DELETE /devices/{id}` et `/uisp/sync` par la même occasion (situation constatée le **2026-08-11** : l'équipe paiement détenait la clé maîtresse). Ne **retombe pas** sur l'auth `/fai` : bloquer un abonné et écrire dans le contrôleur sont deux pouvoirs distincts. Vide = repli sur l'auth normale (`API_KEY`/session), c.-à-d. ce qu'on veut éviter. Router séparé `endpoints/uisp_assign.py` — une dépendance de router étant **additive et non surchargeable par route**, c'est la seule façon de cloisonner sans ouvrir `/uisp/sync`. ⚠️ **Les 6 clés doivent porter des valeurs DISTINCTES** : `_validate_production_secrets` **refuse de démarrer** si deux d'entre elles partagent une valeur — une duplication annulerait le cloisonnement en silence (qui tient l'une tient l'autre) et aucun test d'isolation ne la verrait, ces tests comparant des comparateurs et non les valeurs déployées. Verrouillé par `tests/test_uisp_assign_scoped_key.py` |
| `CONTENT_BLOCK_API_KEY` | **Clé API cloisonnée aux seules routes `/content-filter`** (filtre de contenu par plateforme, indexé par MAC), tenue par le système tiers qui pilote les options de filtrage vendues à l'abonné. ⚠️ Ne **retombe pas** sur l'auth `/fai` : filtrer TikTok chez un abonné et lui **couper la ligne** sont deux pouvoirs distincts, tenus par deux systèmes distincts — partager une clé rendrait chacun capable du travail de l'autre. Vide = repli sur l'auth normale (`API_KEY`/session), c.-à-d. ce qu'on veut éviter. ⚠️ **Les 6 clés doivent porter des valeurs DISTINCTES** (cf. `UISP_ASSIGN_API_KEY`). Verrouillé par `tests/test_content_filter_api.py` |
| `CLIENT_SIGNAL_API_KEY` | **Clé API cloisonnée à la seule route `GET /client-signal`** (qualité du signal et de la latence d'un abonné, par MAC de son LR), tenue par le système tiers qui interroge la qualité de service. ⚠️ Ne **retombe** ni sur l'auth `/fai` ni sur celle de `/content-filter` : **LIRE** la qualité d'un lien et **AGIR** sur l'abonné (le couper, filtrer son trafic) sont des pouvoirs distincts, tenus par des systèmes distincts. ⚠️ Même raison d'être que `UISP_ASSIGN_API_KEY` : la route est servie sur la **VIP `.229`** qui fronte l'**API ENTIÈRE**, donc sans clé dédiée la faire consommer par un tiers oblige à lui confier `API_KEY` — `DELETE /devices/{id}` et `/uisp/sync` compris. ⚠️ **Pas de router séparé** ici (contrairement à `/fai/verify` et `/uisp/assign`) parce que `/client-signal` a son **propre préfixe** et ne porte qu'**une** route : aucune voisine dont la clé hériterait. Corollaire à ne pas rater — une dépendance de router étant **additive**, toute route ajoutée dans `endpoints/client_signal.py` s'ouvrirait à cette clé **en silence** ; elle doit aller ailleurs. Vide = repli sur l'auth normale (`API_KEY`/session), c.-à-d. ce qu'on veut éviter. ⚠️ **Les 6 clés doivent porter des valeurs DISTINCTES** (cf. `UISP_ASSIGN_API_KEY`). Verrouillé par `tests/test_client_signal_scoped_key.py` |
| `SITE_STATUS_API_KEY` | **Clé API cloisonnée à la seule route `GET /site-status`** (état up/down de chaque site), tenue par un système tiers. Même raison d'être que `CLIENT_SIGNAL_API_KEY` (route servie sur la VIP `.229` qui fronte l'API entière), sans repli sur aucune autre clé cloisonnée. ⚠️ **Valeur distincte des 6 autres clés** (refus de démarrer sinon). Vide = repli sur l'auth normale. Verrouillé par `tests/test_site_status.py` |
| `TICKETING_API_KEY` | **Clé API cloisonnée aux seules routes `/antennas`** (suppression / remplacement d'une antenne abonnée), tenue par **S-Ticketing**. Ces routes **écrivent dans UISP** (token d'écriture) et **suppriment des lignes** de notre base — pouvoir qu'aucun autre tiers ne détient, donc aucun repli sur une autre clé cloisonnée. Préfixe propre : ⚠️ toute route ajoutée dans `endpoints/antennas.py` s'ouvrirait à cette clé **en silence**. ⚠️ **Valeur distincte des autres clés** (refus de démarrer sinon). Vide = repli sur l'auth normale. Doc : `docs/api-antennas.md`. Verrouillé par `tests/test_antennas_api.py` |
| `UISP_WRITE_API_TOKEN` | Token UISP **séparé, en écriture**, réservé à l'association équipement ↔ client CRM (`POST /uisp/assign`). Tout le reste — dont le `uisp_sync_job`, qui parcourt ~1300 équipements **sans surveillance** — garde `UISP_API_TOKEN` en **lecture seule** : aucun job de fond ne peut alors modifier le contrôleur, quoi qu'il arrive, et le token d'écriture est révocable sans interrompre la supervision. Vide = repli sur `UISP_API_TOKEN` |
| `UNBLOCK_BALANCE_CHECK_ENABLED` / `CRM_API_URL` / `CRM_API_KEY` / `UNBLOCK_MAX_OUTSTANDING` / `CRM_REQUEST_TIMEOUT` | **Contrôle du solde CRM avant un déblocage client** (défauts `true` / vide = `${UISP_BASE_URL}/crm/api/v1.0` / vide / **150** / 10 s). `CRM_API_KEY` = **App Key CRM** (CRM → Paramètres → Sécurité → App keys, lecture), envoyée en `X-Auth-App-Key` — l'API CRM refuse le token NMS. Champs lus : `accountOutstanding` du client + `totalPrice` de ses abonnements (règle : voir `POST /fai/unblock`). ⚠️ **Fermé par défaut** : clé absente = TOUT déblocage d'un abonné rattaché au CRM est refusé (503) — la poser **avant** de déployer. Voir `POST /fai/unblock` |
| `UISP_ROCKET_SSH_USERNAME` / `UISP_ROCKET_SSH_PASSWORD_TEMPLATE` | Creds posés sur un Rocket créé par le sync. `{site}` = code extrait du nom de site UISP (`A2 SNDE`→`SNDE`). Défaut `ubnt` / `A2{site}@4321$A2` |
| `UISP_DEVICE_KEY` | **Clé d'enrôlement du contrôleur** (UISP → Paramètres → Équipements), forme `wss://<hôte>:443+<jeton>+<option TLS>`. **UNE seule valeur pour tout le parc** — c'est un identifiant du contrôleur, pas de l'équipement. Posée sur un CPE par `ssh_service.set_uisp_key` pour le faire apparaître dans l'inventaire (cf. **Enrôlement UISP** ci-dessous). Vide = enrôlement indisponible (l'API répond 409 au lieu d'écrire une config vide) |
| `UISP_POWER_API_USERNAME` / `UISP_POWER_API_PASSWORD` | Creds API posés sur un UISP Power créé par le sync (défaut `ubnt` / `A2@uispp2025`) |
| `UISP_AF60_SSH_USERNAME` / `UISP_AF60_SSH_PASSWORD` | Creds API posés sur un AF60 créé par le sync (défaut `ubnt` / `A2F60@4321`) |
| `NETFLOW_COLLECTOR_ENABLED` | Active le collecteur NetFlow (container `netflow-collector`, RUN_MODE=collector). Le container existe pour ça ; `false` = il idle (défaut `false`) |
| `NETFLOW_LISTEN_PORT` | Port UDP d'écoute du collecteur (défaut 2055). Publié **uniquement sur l'IP LAN** via `docker-compose.lan.yml`, **jamais 0.0.0.0** ; restreindre la source au routeur au firewall (NetFlow non authentifié). Sur le MikroTik : exporter vers `${LAN_BIND_IP}:2055` |
| `NETFLOW_FLUSH_INTERVAL_SECONDS` | Fréquence d'écriture de l'agrégat mémoire → `traffic_dest_stats` (défaut **60**) |
| `NETFLOW_BUCKET_MINUTES` | Fenêtre agrégée (défaut **1** min → débit « live » en Gb/s ; le débit = bytes ÷ bucket s) |
| `NETFLOW_INTERNAL_PREFIXES` | Préfixes traités comme **INTERNES** (notre côté). L'extrémité interne d'un flux = le client ; l'autre = l'opérateur Internet attribué. CSV de CIDR — **DOIT inclure RFC1918/CGNAT ET tout notre bloc public** (les clients ont des IP publiques dans `102.215.95.0/24`, pas seulement le /30 WAN), sinon les flux **descendants** (opérateur → client 102.215.95.x) sont vus opérateur↔opérateur et ignorés (download à 0). Le collecteur logue par cycle `down/up/skip_both_public/skip_lan` + un échantillon `src→dst` des flux rejetés pour révéler l'adressage à couvrir |
| `IPTOASN_V4_PATH` / `IPTOASN_V6_PATH` | Datasets **BGP iptoasn.com** (IP→ASN+opérateur), source ASN **primaire** (bien plus complète que GeoLite2 pour la longue traîne). Défaut `/app/data/ip2asn-v4.tsv.gz` / `-v6`. Voir `backend/data/README.md` |
| `GEOIP_ASN_DB_PATH` | Base MaxMind GeoLite2-ASN (.mmdb), **fallback** quand iptoasn ne répond pas. Défaut `/app/data/GeoLite2-ASN.mmdb`. Aucune source = tout agrégé sous "Indéterminé" |
| `CLIENT_CONSUMPTION_REFRESH_HOUR` | ⚠️ **Sans effet depuis le 2026-09-25** — les deux matviews de consommation (`client_consumption_30d` / `_7d`) et leurs REFRESH ont été **supprimés** (migration `i5d6e7f8a9b0`) : les fenêtres 7 j et 30 j sont servies par le **résumé quotidien**. Le réglage reste déclaré pour qu'un `.env` qui le porte encore ne fasse pas échouer le démarrage. Ce qu'il pilotait relisait `device_metrics` sur toute la fenêtre (> 19 min d'E/S, incident 2026-07-20) et **interdisait la rétention** : purger au-delà de 7 j aurait fait afficher une consommation de 30 j calculée sur 7 |
| `DEVICE_METRICS_RETENTION_ENABLED` / `DEVICE_METRICS_RETENTION_DAYS` / `DEVICE_METRICS_RETENTION_INTERVAL_MINUTES` | **Rétention sur `device_metrics`** (défauts `true` / **7** j / 6 h), active depuis le 2026-09-25 — jusque-là c'était la **seule table du projet sans aucune rétention** (58,4 M lignes / 5,9 Go au 2026-09-24), parce qu'une consommation se **calcule** par différences successives sur ses compteurs. ⚠️ Ne purge **QUE les 4 compteurs d'octets** : toutes les autres métriques sont écrasées en place (1 ligne par `(device, metric)`), les purger sur une date ferait perdre sa dernière valeur connue à un équipement qui n'est plus interrogé — il disparaîtrait de `/lr-health` **en silence**. ⚠️ Ne purge **jamais au-delà de ce que le résumé quotidien a totalisé** (et rien du tout tant qu'il est vide) : une journée non résumée purgée serait perdue pour de bon. ⚠️ **Plancher DÉRIVÉ des fenêtres de `/clients`** (`consumption_service.deepest_raw_window_days() + 1`, soit 31 j aujourd'hui) : elles sont glissantes, donc leur bord le plus ancien se calcule sur des relevés aussi profonds que la fenêtre. Un réglage plus court est **relevé et journalisé**, jamais appliqué tel quel. Suppression **par lots** commités. Verrouillé par `tests/test_device_metrics_retention.py` |
| `CLIENT_CONSUMPTION_DAILY_ROLLUP_HOUR` / `CLIENT_CONSUMPTION_DAILY_MAX_CATCHUP_DAYS` | Heure UTC du **résumé quotidien de consommation** (défaut **2**, avant les REFRESH de 3 h et 4 h qui lisent la même table) et nombre max de journées rattrapées en un passage (défaut 7). Voir **Résumé quotidien de consommation** |
| `TRAFFIC_STATS_RETENTION_DAYS` | Rétention batchée de `traffic_dest_stats` (défaut 90 ; `traffic_stats_retention_job`) |
| `LR_METRIC_HISTORY_BUCKET_SECONDS` | Largeur d'un bucket de l'historique des courbes (défaut **60** s = un point par relevé de poll, la résolution max que les données permettent). 300 divise le volume par ~3. **Le bucket n'est PAS le facteur limitant pour la latence** : sa sonde tourne toutes les 3 min (`LR_LATENCY_INTERVAL=180` en prod) et un tour dure 100-480 s → un client produit une mesure toutes les 3-8 min quoi qu'on règle ici. Changer la valeur ne réécrit pas les lignes existantes |
| `LR_METRIC_HISTORY_RETENTION_DAYS` | Rétention batchée de `lr_metric_samples` (historique des courbes de la fiche, défaut **30** j ; `lr_latency_retention_job`). Coût ∝ au nombre de métriques ET à la largeur de bucket : à 60 s, ~800 LR × 1440 buckets/j × N métriques ≈ **110 M lignes** à 30 j — surveiller l'autovacuum |
| `LR_METRIC_HISTORY_RETENTION_INTERVAL_MINUTES` | Intervalle du `lr_latency_retention_job` (défaut 360 = 6 h) |

## État d'implémentation

### Terminé
- [x] Structure complète du projet
- [x] FastAPI + lifespan + exception handlers
- [x] Config via env (pydantic-settings, computed fields)
- [x] PostgreSQL + SQLAlchemy async
- [x] Alembic + migrations
- [x] CRUD complet `/api/v1/devices` + endpoints diagnostics SSH/ping
- [x] Health check `/api/v1/health` (public, test DB inclus)
- [x] APScheduler + **7 jobs planifiés**
- [x] **Docker Compose** — 3 containers : postgres + backend + **frontend Next.js**
- [x] Entrypoint auto-migrations + dev/prod modes
- [x] Ruff + pre-commit
- [x] **Ping ICMP async** — `app/services/poller.py`
- [x] **Incidents automatiques** avec déduplication — `app/services/incident_service.py`
- [x] **Notifications** (WhatsApp Ultramsg — unique transport ; envoi email retiré du projet) — `notification_service.py` + `whatsapp_service.py`
- [x] **SNMP Ubiquiti** — `snmp_service.py` (radio ath0/eth0 + switch ports 1..N)
- [x] **UISP Power polling** — `uisp_power_service.py` (voltage, current, power, batterie)
- [x] **API HTTP LTU Rocket** — `ltu_api_service.py` (signal, CCQ, CINR, TX/RX rates, CPE peers, distance)
- [x] **Sonde LR → Internet** — `ssh_service.py` + `lr_internet_probe_job` (un seul SSH/LR/cycle : ping vers Google, deux signaux en sortie — `lr_no_transit` binaire et `lr_latency_high` continue)
- [x] **Moteur de règles d'alerte** — `alert_rules.py` (10+ règles : signal, CCQ, CINR, capacité, erreurs, interfaces, CPE, throughput anomaly EMA)
- [x] **Alert engine** — `alert_engine.py` (évalue règles, gère AlertState DB, ouvre/résout incidents)
- [x] **AlertState persisté en DB** — compteurs anti-flapping survivent aux redémarrages (sauf ping = in-memory)
- [x] **21 alert_types** centralisés — `core/alert_constants.py`
- [x] **Détection anomalies radio** — signal dBm, CCQ, CINR, capacité lien, taux d'erreurs
- [x] **Détection anomalies power** — batterie + voltage hors plage (20–56 V)
- [x] **Détection port switch** — port DOWN ou vitesse < 1000 Mbps, sur **tous** les ports portant un équipement supervisé. ⚠️ **Ces deux règles n'avaient jamais pu se déclencher** avant le 2026-07-30 : elles étaient gardées sur `rocket_port_index`, colonne qu'aucun code ne renseignait (NULL partout). Le port de chaque équipement est désormais **auto-détecté** depuis la table d'apprentissage MAC du switch (`switch_port_service` + `switch_port_mapping_job`). Voir **Surveillance des ports de switch**
- [x] **Digest warnings** — `digest_service.py` + `warning_digest_job` (regroupement 15 min)
- [x] **Auto-découverte LTU LR** — le job LTU API lit les CPE peers du Rocket et établit la hiérarchie parent/enfant automatiquement
- [x] **Authentification API** — API key via header `X-API-Key` (`app/api/deps.py`)
- [x] **Notifications — WhatsApp (Ultramsg) remplace l'email** — depuis le 2026-06-11 le canal résolu depuis l'env est **WhatsApp** (`WHATSAPP_ENABLED` + `WHATSAPP_INSTANCE_ID` + `WHATSAPP_TOKEN` + `WHATSAPP_GROUP_ID`) : tout le pipeline d'incidents (immédiat + digest + sécurité) part vers le **groupe WhatsApp** via `whatsapp_service` (`POST /{instance}/messages/chat` Ultramsg). **L'envoi d'email a été entièrement retiré du projet (2026-06-16)** : `email_service`, l'endpoint `/system/test-email`, le job d'instabilité ping (`ping_instability` + son email), la config SMTP et la dépendance `aiosmtplib` sont supprimés. Diagnostic restant : `POST /api/v1/system/test-whatsapp`. Le registre `alert_policy.py` reste interne ; ses jeux de canaux pointent tous sur `AlertChannel.WHATSAPP`. **Restriction (2026-06-11)** : WhatsApp ne pousse QUE les alert_types de la liste blanche `WHATSAPP_ALERT_TYPES` (`alert_constants`) : `switch_port_speed_low`+`switch_port_down`, `device_flapping`, **`battery_internal_low` (Li-Ion UPS < 50%) + `battery_external_low` (banc plomb < 30%)**, `af60_link_substandard`+`af60_link_down` (lien P2P dégradé = capacité < **1.95 Gb/s**, cf. `af60_total_capacity_min_mbps`), **équipement injoignable** `rocket_down`+`switch_down`+`device_unreachable`+`airmax_down` (un UISP Power down est couvert par `device_unreachable` ; `uisp_power_unreachable` plus émis, pour éviter le doublon), plus la latence réseau (envoi direct du `network_latency_aggregate_job`). **UISP Power notifie = 2 alertes batterie + down** (voltage / ancienne alerte batterie unique retirés ; **coupure secteur `mains_power_lost` conservée et affichée dans /incidents mais NON notifiée**). Toute autre anomalie (qualité radio, voltage, coupure secteur, **sécurité**, découverte LR…) ouvre/résout son incident en DB mais **n'est notifiée nulle part**. Le chokepoint est `notification_service._dispatch` (+ `notify_security_event` + collecte du digest). (Historique 2026-06-09 : avant WhatsApp, l'email était env-only `SMTP_ENABLED`+`NOTIFICATION_EMAILS` ; `notification_channels`/`/notification-channels` et `/alert-policies` supprimés.)
- [x] **Formatage des alertes** — `alert_formatter.py` (messages WhatsApp contextualisés par type)
- [x] **API incidents** — `GET/PATCH /api/v1/incidents` (filtres status/severity/device_id/alert_type)
- [x] **Résolution = suppression** — pas d'archive : à la résolution, `incident_service.resolve_incidents` **hard-delete** l'incident. **Exception** : les types de **disponibilité** (`AVAILABILITY_ALERT_TYPES` dans `alert_constants` = `rocket_down`, `switch_down`, `device_unreachable`, `uisp_power_unreachable`, `airmax_down`) sont conservés en `status=resolved` car le **Journal des coupures** (`network_uptime_service`) reconstruit l'historique + la dispo % depuis leur `resolved_at`. La notification de résolution part quand même pour les incidents purgés (objets encore en mémoire). La page `/incidents/archive` et le lien sidebar ont été supprimés.
- [x] **Pas d'audit trail des notifications** — la table `alerts` et la page `/notifications` ont été **supprimées** (2026-06-09, migration `a8b9c0d1e2f3`). Les notifications sont toujours **envoyées** mais aucune ligne d'audit n'est persistée.
- [x] **Contrôle d'identité avant blocage** (2026-07-22) — une fiche cible une **MAC**, mais la session SSH part sur une **IP** que le DHCP a pu redonner à un autre abonné. `ssh_service.identity_refusal` lit les MAC de toutes les interfaces de l'équipement joint (une commande sur la session **déjà ouverte** — le coût sur ces radios, c'est la poignée de main, pas la lecture) et **refuse d'agir** si la MAC attendue n'y est pas. Câblé sur les **trois** chemins (`set_lan_interface`, `set_whatsapp_only`, `set_content_block`). ⚠️ **Invérifiable = autorisé** : un firmware sans `/sys/class/net` rendrait sinon tout blocage impossible sur cette famille — on ne refuse que sur preuve positive. Le refus est **structurel** (le job d'enforcement sort la ligne de sa boucle, `block_unenforceable_reason` posé) et journalisé sous l'action dédiée **`IDENT_KO`** (« Identité refusée », violet sur `/fai-journal`) — distincte d'`ABANDON` : ici il n'y a rien à réparer sur l'équipement, c'est la fiche qui est périmée.
- [x] **Blocage internet client (2 modes)** — SSH sur le LR. Mode `full` : shutdown du port LAN (`lan_interface`). Mode `whatsapp_only` : **3 couches** sur le LR pour vraiment séparer WhatsApp de FB/IG (qui partagent les IP Meta) : (1) DNAT en `iptables -t nat PREROUTING` redirigeant tout DNS du sous-réseau client vers le dnsmasq du LR (anti-bypass `8.8.8.8`), (2) entrées `address=/<domaine>/0.0.0.0` ajoutées à `/etc/dnsmasq.conf` pour FB/IG/Messenger/Threads (résolus en `0.0.0.0` → connexion immédiate impossible), (3) chaîne `CLIENTBLOCK` sur `FORWARD` autorisant DNS + plages Meta (`WHATSAPP_ALLOW_CIDRS`), `DROP` le reste. **Quirk terrain (airOS 8) : `kill -HUP dnsmasq` n'applique pas les `address=` — il faut `killall dnsmasq` (airOS le respawn).** Mode persisté (`block_mode`) + `client_blocked` en DB + job `client_block_enforcement_job` qui ré-applique le mode actif toutes les 120 s (survit au reboot du LR — airOS régénère `/etc/dnsmasq.conf` au boot, l'enforcement remet le bloc dans la minute). **Garde-fou dynamique du mode `full`** : avant un shutdown, `ssh_service._collect_forbidden_ifaces` calcule en direct sur le LR les interfaces du chemin SSH/route par défaut (+ membres de bridge, parents VLAN) et refuse de les couper. **Défaut `lan_interface` par famille** : `client_block_service.default_lan_interface(model_variant)` → `eth0.1` (LTU) / `eth0` (airMAX), appliqué à la création par `discovery_service` et backfillé par la migration `m4e5f6a7b8c9`. Remplace l'ancien `is_suspended` (flag no-op supprimé)
- [x] **Routes vers Internet** (2026-08-17) — par site, **toutes** ses sorties vers la racine, la **meilleure** (la plus grande marge restante, en Mb/s) et le **maillon qui bride** de chacune. Distingue les sites qui **décident** de ceux qui **subissent**. Panneau latéral de `/topology` + clé `routes` de `/network-topology` + `--site` du script. ⚠️ Chemins permis par le **câblage** : ni OSPF ni la table de routage ne sont lus. Voir **Routes vers Internet**
- [x] **Dashboard frontend** — Next.js avec pages : devices, incidents, etc.

### Jobs planifiés actifs
| Job | Intervalle | Rôle |
|---|---|---|
| `heartbeat_job` | 60s | Sanity check scheduler |
| `infra_ping_job` | `ping_interval_seconds` (30s) | Ping ICMP de l'**INFRA** (Rockets base / switches / UISP Power / AF60) — groupe scheduler **fast**. Le SEUL des deux à ouvrir/résoudre les incidents `*_down`. Params fping fiables (`ping_infra_retries`=2, `ping_infra_timeout_ms`=1200) sur un petit lot. Voir **Fiabilité du ping** ci-dessous. |
| `client_ping_job` | `client_ping_interval_seconds` (60s) | Ping ICMP des **LR clients** — **container dédié `scheduler-ping-lr`** (groupe `ping-lr`), isolé de `fast`. Un LR down = panne côté abonné → **aucun incident infra**, seul le statut bascule (+ purge de ses incidents ouverts, devenus du bruit). Sondé moins souvent que l'infra. |

#### ⚠️ Interblocages `device_metrics` — ordre de verrouillage (2026-08-11)

**103 `deadlock detected` en 24 h** relevés en prod. Le mécanisme : le sweep de
ping mute `status`/`last_seen` de ~200 équipements **par transaction** (commit par
paquets), pendant que les jobs de poll écrivent les mêmes lignes `devices`. Deux
transactions qui prennent ces verrous dans un **ordre différent** forment un
cycle, et Postgres en tue une.

Or aucun des deux côtés n'avait d'ordre stable : le `select(Device)` du sweep
n'avait **aucun `order_by`**, et les phases 2 des polls itéraient `fetched`, dont
l'ordre suit l'**achèvement des requêtes réseau** — donc change à chaque tour.

**Les logs Postgres nomment TOUJOURS la même paire**, dans les deux sens :

```
Process A: UPDATE devices SET last_seen=…          WHERE devices.id = $3
Process B: UPDATE devices SET last_discovered_at=… WHERE devices.id = $3
```

`last_seen` = le sweep de ping. `last_discovered_at` = la **découverte**
(`reconcile_peers`), qui parcourait ses peers dans l'ordre où la **radio** les a
annoncés — donc un ordre différent à chaque tour. ⚠️ **Ordonner un seul des deux
côtés ne sert à rien** : c'est tout le monde ou personne.

**Règle à tenir : toute boucle SÉQUENTIELLE qui écrit des lignes `devices` les
parcourt par `id` croissant.** C'est la discipline classique d'ordre de
verrouillage : si tout le monde prend dans le même sens, aucun cycle ne peut se
former. Appliqué au sweep de ping (`order_by(Device.id)`) et aux 5 phases 2
(`sorted(...)`), verrouillé par
`tests/test_snmp_poll_device_isolation.py::test_every_write_loop_takes_its_locks_in_the_same_order`.

Côté découverte, `discovery_service._peers_in_lock_order` pré-résout les MAC en
**un `SELECT`** (aucun verrou) pour trier par `devices.id`. ⚠️ L'**index d'origine
est conservé** : il nomme les peers sans MAC, le renuméroter renommerait des CPE
à chaque cycle. Une MAC inconnue (= création) part **en fin** de liste : sa ligne
n'existe pas encore, elle ne peut entrer en conflit avec personne. Verrouillé par
`tests/test_discovery_lock_order.py`.

⚠️ **Exception : un persist CONCURRENT** (`asyncio.gather` du job airOS) n'est pas
concerné — trier un générateur ne sérialise rien. Sa protection est structurelle :
UNE session par équipement, donc une transaction qui ne tient jamais qu'une ligne
et ne peut pas former de cycle seule.

⚠️ Ça **réduit** sans éliminer : un interblocage reste possible (une transaction
de poll couvre un Rocket ET ses LR, dont les id ne sont pas contigus). L'isolation
par équipement de la phase 2 reste donc indispensable — elle transforme un
conflit en une ligne de log au lieu d'une perte de cycle.

##### Attendre un verrou coûte autant qu'un interblocage (2026-09-15)

Mesuré par `scripts/diag-perf.sh` le 2026-09-11 : **27 échantillons Postgres sur
49 attendaient un verrou `advisory`**, alors que la machine avait 80 % de CPU libre
et que les tours de `ltu_api_poll`/`airos_api_poll` frôlaient leur intervalle
(moyenne ~58 s pour 60 s, pointes à ~290 s). Deux causes, deux correctifs :

1. **Des tâches parallèles qui visaient le même verrou.** La file de la phase 2
   concurrente était construite **Rocket par Rocket** ; les 8 tâches simultanées
   tiraient donc presque toujours des LR du **même** Rocket et se sérialisaient
   sur sa clé. `jobs._interleave_by_parent` sert désormais la file en
   **tourniquet par clé de verrou** (LTU et airOS). ⚠️ Réservé aux files
   **concurrentes** : une boucle séquentielle reste tenue à l'ordre par id.
2. **Trop d'allers-retours sous verrou.** Par LR et par poll, le moteur d'alertes
   faisait ~20 requêtes : 1 SELECT d'`AlertState` **par règle**, et 1 SELECT
   d'incident « à résoudre » par règle saine — même quand rien n'était ouvert,
   c.-à-d. **toujours** sur un LR, dont les incidents ne sont jamais stockés.
   S'y ajoutaient un upsert par courbe (jusqu'à 8). Désormais :
   - les `AlertState` d'un device sont chargés **en une requête** au début de
     `evaluate_device_metrics` (`alert_engine._STATE_CACHE`, ContextVar limitée à
     l'évaluation — une fonction de remplacement de même signature, dans les
     tests, reste compatible) ;
   - on ne **résout** que les types réellement ouverts (liste déjà chargée pour
     l'hystérésis, suivie au fil des règles) ;
   - les courbes d'un relevé partent en **une instruction multi-lignes**
     (`lr_metric_history_service.record_samples`, lignes triées par nom de
     métrique : deux écrivains du même device verrouillent dans le même ordre).

Verrouillé par `tests/test_poll_db_roundtrips.py` et `tests/test_alert_engine.py`.

#### Fiabilité du ping (les deux sweeps) — `_ping_sweep` dans `jobs.py`
Le sweep se fait en **un seul process `fping`** (`poller.ping_hosts_bulk` → `{ip: reachable}`) plutôt qu'un sous-process `ping` par device : à 600+ devices, le `gather` de N `ping` spawnait des centaines de process qui se starvaient → faux « down » de masse + cycle qui débordait. Coût **plat** quelle que soit la taille du parc. Requiert `fping` dans l'image (Dockerfile) ; fallback `ping` par hôte borné s'il manque.

⚠️ **Le fping groupé n'est qu'un PRÉ-FILTRE : il ne décide JAMAIS seul qu'un device est down.** Le CPU de management des radios Ubiquiti rate-limite l'ICMP, et ce rate-limit frappe **tout le burst d'un coup** → les sondes d'un même hôte partent dans la même rafale et se font jeter ensemble, à chaque cycle. Un LR sain, joignable en HTTPS, restait ainsi « HORS LIGNE » (constaté 2026-07-17). Donc tout hôte que le fping déclare injoignable est **re-pingé ISOLÉMENT** hors burst (`_reconfirm_unreachable`, `ping -c 2 -W 2`) avant d'être compté KO : une radio saine répond du premier coup. Coût **nul** quand tout répond. Le log `X/Y suspect(s) répondent au ping isolé` mesure les faux down rattrapés.

Réglages **séparés par famille**, aucun budget partagé (`ping_infra_reconfirm_*` / `ping_client_reconfirm_*`) : régler les LR ne peut pas dégrader la mesure de l'infra.

⚠️ **Un device sans IP sort du sweep** (`ip_address IS NOT NULL` dans la requête) — donc **plus rien n'écrit son `status`**, qui reste figé sur sa dernière valeur. Un LR dont l'IP est libérée au churn DHCP (`discovery_service._release_ip_if_held`) alors qu'il était `up` s'affichait ainsi « EN LIGNE » **indéfiniment**, avec une `last_seen` qui vieillissait (constaté 2026-07-21, dernière vue à 17 h). Corrigé : nuller l'IP remet le `status` à **`unknown`** et purge son compteur `_ping_failures` ; l'UI rend `unknown` en **rouge** (badge INCONNU) et non plus en bleu neutre. Les lignes déjà figées sont rattrapées par la migration `aa1b2c3d4e5f`. **Règle générale : tout chemin qui retire un device du sweep doit écrire son statut, sinon il ment pour toujours.**

**Statut `down` seulement au seuil anti-flap** (`ping_down_threshold`=3), jamais sur un seul paquet perdu — sinon un Rocket qui route le trafic + répond à son API s'affichait « HORS LIGNE » et sortait des polls API/SNMP (qui filtrent `status=up`). L'incident `*_down` suit le même seuil.
| `snmp_poll_job` | 60s | Métriques SNMP des **RADIOS** (Rockets LTU/airMAX, ath0/eth0) → alert engine. ⚠️ **Les switches ont leur PROPRE job** depuis le 2026-08-11 (`switch_snmp_poll_job`) — voir ci-dessous. Les deux appellent le même corps `_run_snmp_poll(device_types, label)` ; seule la sélection change. **Concurrent** : Phase 1 fetch SNMP (+ découverte airMAX) de tous les rockets/switches en parallèle (sémaphore `snmp_concurrency=30`), Phase 2 persist/alert/ports en série DB. Avant : série → un tour dépassait 60 s, aggravé par les timeouts des airMAX SNMP-off qui s'additionnaient. Persistance via `persist_device_metrics` (cf. **Politique device_metrics** ci-dessous) : seules les métriques de `HISTORY_METRICS` sont empilées, le reste (tout le switch, noise, rates…) est écrasé en place (1 ligne/`(device_id, metric_name)`). Au 1er cycle après bascule d'une métrique en collapse, le DELETE absorbe son backlog historique, dans le scheduler — surtout PAS dans une migration de démarrage (un bulk delete bloquait le healthcheck backend, cf. no-op `u2a3b4c5d6e7`). |
| `power_poll_job` | 30s | API REST UISP Power (voltage, batterie). ⚠️ **Tout job `@_timed_job` est rejoué UNE fois si l'OUVERTURE d'une connexion à la base échoue** (2026-09-26, `_db_connect_failure`) : 3 plantages en 12 h sur `socket.gaierror` — le DNS interne de Docker n'avait pas résolu `postgres`, Postgres n'a jamais vu la tentative. Détection par la **pile** (frame du pool SQLAlchemy / connecteur asyncpg), jamais sur un `OSError` quelconque : une panne SSH vers une radio ne doit pas rejouer un job entier. Verrouillé par `tests/test_job_db_connect_retry.py` |
| `ltu_api_poll_job` | 60s | API HTTP LTU Rocket (signal, CCQ, CINR, CPE auto-discovery) → alert engine + check topologie via `peer.remote.netMode` (router/bridge) par LR, sans SSH. **Concurrent** : Phase 1 fetch tous les Rockets en parallèle (sémaphore `_LTU_POLL_CONCURRENCY=10` + deadline global `_LTU_POLL_DEADLINE_S=40s`), Phase 2 persist/découverte/alerting en série DB. Avant : série → un tour dépassait 60 s → cycles sautés (`max instances reached`) → découverte en retard de plusieurs min. |
| `airos_api_poll_job` | 60s | **Poll par l'AP pour les M5 SEULEMENT** (2026-07-21) : interroge chaque **Rocket airMAX** (`status.cgi`), dont `wireless.sta[]` rend tous ses abonnés d'un coup, et n'en retient que les **LiteBeam M5** (`parse_airos_ap_stations` → fan-out par **MAC**). Le M5 y gagne ce qu'il ne sait pas produire : une **capacité en Mb/s** (il n'expose qu'un taux PHY), un potentiel, sa distance, son netrole et son hostname. ⚠️ **Les 5AC gardent leur poll HTTP direct** : leur **consommation** vient des compteurs du CPE (`sta[0].stats`) depuis toujours, et le compteur que l'AP tient pour une station est un cumul d'une **autre origine** (**55,46 Gio vu par l'AP contre 2,03 Gio vu par le CPE**, même client même instant) — y basculer ferait **facturer l'écart**. Comme le poll direct doit tourner pour les compteurs, il fournit déjà tout le reste. ⚠️ **Étiquettes** : `dl_*`/`ul_*` sont **absolues** (identiques des deux côtés) mais `rx`/`tx` sont **relatives à qui répond** et sont **croisées** côté AP. ⚠️ L'AP n'émet **ni compteurs** (conso) **ni CINR pour une station airOS 6** (il annonce 3 dB quand le SNR réel est de 25 → tous les M5 sous le seuil critique) ; leur CINR/CCQ vient du SSH `wstalist`, leur débit est **dérivé** de leurs compteurs. ⚠️ **Deux portées à ne pas confondre** (2026-07-22) : le fan-out des **métriques** reste M5-only, mais la **réconciliation d'identité** (`reconcile_peers` sur `mac` + `remote.ipaddr` + `hostname` + `platform`) s'applique à **TOUTES** les stations de l'AP, 5AC comprises. C'est le seul chemin qui suive un abonné qui **roame** vers un autre AP : le poll direct le vise à son **ancienne IP** (morte) et ne tourne que sur les LR `status="up"` → une fois `down` il ne repasse **jamais** up, et `discover_airmax_peers` (SNMP, souvent éteint sur ces radios) est le seul autre à savoir re-rattacher. Le sync UISP voit le bon AP (`uisp_ap_name`) mais n'écrit **que** les colonnes `uisp_*`. Sans cette réconciliation un 5AC roamé restait affiché **hors ligne sur son ancien site avec son ancienne IP**, indéfiniment |
| `lr_internet_probe_job` | 60s | SSH sur **chaque LR** avec credentials → `ping -c 5` vers `LR_LATENCY_TARGET` (8.8.8.8). ⚠️ **Les LR bloqués (`client_blocked`) sont EXCLUS de la sonde** : l'abonné est coupé délibérément, mesurer la latence d'un accès qu'on a soi-même fermé ne renseigne sur rien, et le `client_block_enforcement_job` ouvre déjà sa propre session SSH sur ces mêmes LR toutes les 120 s — chaque session économisée retourne au budget du tour, la ressource rare de ce job (100-480 s à ~557 LR). L'exclusion porte sur l'**intention** en base, pas sur la coupure constatée. **Leur `lr_latency_ms` collapse est PURGÉ** à l'exclusion : cesser de mesurer ne doit jamais laisser une mesure derrière soi — sinon la dernière valeur d'avant le blocage resterait figée en base pour toujours et `/lr-health` (comme le contrôle quotidien `network_latency_aggregate_job`) continuerait de compter cet abonné en « latence élevée ». Même geste et même raison que la purge du cas « pas de transit ». Retour dans la sonde au déblocage, dès le cycle suivant. Détecte à la fois la perte de transit (`lr_no_transit` après 2 cycles KO) et la dégradation de latence (`lr_latency_high` si avg ≥ 100 ms sur 3 cycles). Le RTT part dans `persist_device_metrics`, qui l'écrit **deux fois** : en `device_metrics.lr_latency_ms` (collapse = dernière valeur, lu par `/lr-health`) **et**, `lr_latency_ms` étant dans `GRAPH_METRICS`, dans `lr_metric_samples` (bucket 5 min = la SÉRIE du graphe client). Pas de transit → **rien** n'est écrit dans l'historique et la métrique collapse est purgée → le graphe montre un trou, pas un 0. **Effet de bord (2026-07-23)** : comme la session SSH a déjà lieu, il **persiste l'issue SSH** dans `lrs.ssh_status`/`ssh_error`/`ssh_checked_at` via `ssh_service.classify_probe_ssh_status(ssh_ok, used_pw, msg)` (`ok`/`auth_failed`/`ssh_disabled`/`host_key_mismatch`/`unreachable`) — `used_pw` non nul = auth OK même si exec timeout (pas un refus). Alimente la page « Diagnostics d'accès » |
| `warning_digest_job` | 15 min | Regroupe les warnings en un seul message pour éviter la fatigue d'alerte |
| `client_block_enforcement_job` | 120s | Ré-applique le blocage actif (port LAN ou filtre WhatsApp, selon `block_mode`) sur chaque LR `client_blocked` (survit au reboot du LR). ⚠️ **Concurrent depuis le 2026-09-15** : `_ENFORCE_FANOUT` = **8** LR à la fois, **une session par LR**, relue au moment de le traiter et **commitée avant tout SSH** (plus aucune connexion « idle in transaction » pendant la session). La boucle était SÉRIE : tour moyen 309 s, max 3833 s (64 min) pour un cycle de 120 s, mesuré par `scripts/diag-perf.sh`. **8 et pas 10** : paramiko passe par le pool de threads PAR DÉFAUT (12 threads), partagé par tout `scheduler-heavy`. Sémaphore distinct de `_SSH_CONCURRENCY` (le réutiliser = auto-blocage). Verrouillé par `tests/test_client_block_enforcement_fanout.py`. ⚠️ **Chien de garde SSH de 120 s sur les trois chemins de blocage** (2026-09-26, `_BLOCK_SESSION_HARD_LIMIT_S`) : le fan-out n'avait pas suffi — `scripts/diag_jobs.py` a mesuré un tour de **3644 s** et **121 tours sautés sur 6 h**, parce que le `gather` attend le LR le plus lent et que paramiko a des attentes non bornables (`exec_command`) sur un lien tombé en pleine session. Une session tuée rend un échec **transitoire** (rejoué au cycle suivant), jamais un abandon. Verrouillé par `tests/test_block_session_watchdog.py`. ⚠️ **Un échec d'OUVERTURE de connexion à la base REJOUE le LR** (2 rejeux, 2 s puis 5 s — `_FANOUT_DB_CONNECT_RETRY_S`) au lieu de le sauter (2026-12-21) : 8069 `socket.gaierror` en 24 h sautaient ~20 clients par tour, toujours les premiers de la liste (ceux qui ouvrent les nouvelles connexions du pool), et le rejeu de `_timed_job` n'en voyait aucun puisque `_fan_out` attrape l'exception LR par LR. Détection partagée `app/db/errors.is_db_connect_failure` (une frame du pool/asyncpg dans la pile, jamais un `OSError` quelconque). Cause de l'incident : DNS de l'hôte (`192.168.0.33` mort + domaine `localdomain` poussés par le DHCP de `eno3`) → d'où aussi `POSTGRES_HOST=postgres.` (point final : aucun suffixe de recherche, la base ne dépend plus d'un DNS externe). Verrouillé par `tests/test_enforce_resilience.py` |
| `device_metrics_retention_job` | `DEVICE_METRICS_RETENTION_INTERVAL_MINUTES` (6 h) | **Purge les relevés bruts de compteurs d'octets déjà totalisés** par le résumé quotidien. `device_metrics` était la **seule table du projet qui grossissait sans fin** — une consommation se **calcule** par différences successives, donc répondre à « combien en mars » obligeait à garder tous les relevés de mars. ⚠️ **Ne purge que les 4 compteurs** (`consumption_service.COUNTER_METRICS`) : le reste est écrasé en place et une purge par date lui ferait perdre sa dernière valeur connue. ⚠️ **Se borne au dernier jour résumé** — job de nuit en échec = rien n'est purgé de ces journées-là ; résumé vide = **aucune purge du tout**. ⚠️ **Plancher dérivé** (31 j) : les fenêtres de `/clients` étant glissantes, leur bord le plus ancien lit le brut à leur propre profondeur. Batches commités, groupe **fast**. Voir **Résumé quotidien de consommation** |
| `client_consumption_daily_rollup_job` | **Cron quotidien `CLIENT_CONSUMPTION_DAILY_ROLLUP_HOUR`:00 UTC** (défaut **02:00**, donc AVANT les deux REFRESH de matviews qui lisent la même table) | **Totalise la consommation de LA VEILLE** dans `client_consumption_daily` (1 ligne par device+compteur+jour). Une journée écoulée ne change plus : la somme de deltas est calculée **une fois** au lieu d'être recalculée à chaque affichage depuis les relevés bruts. C'est ce qui rend possible une rétention sur `device_metrics` — **seule table du projet qui grossissait sans fin** (58,4 M lignes / 5,9 Go au 2026-09-24) — sans perdre l'historique de consommation. ⚠️ **Jamais la journée en cours** (total partiel qui serait figé). ⚠️ **Un commit PAR JOURNÉE** : une erreur au 5e jour d'un rattrapage ne perd pas les 4 précédents. Rattrapage borné à `CLIENT_CONSUMPTION_DAILY_MAX_CATCHUP_DAYS` (7) par passage ; l'historique ancien se remplit **une fois** par `scripts/backfill_consumption_daily.py`. Groupe **fast**. Voir **Résumé quotidien de consommation** |
| `unverified_ip_cleanup_job` | `IP_CLEANUP_INTERVAL_HOURS` (12 h) | Retire l'IP des LR que plus aucune source ne confirme (ni UISP actif/récent, ni radio récent, ou IP hors plan) → `status='unknown'`. Groupe **fast**. `ip_hygiene_service.run_cleanup` |
| `traffic_stats_retention_job` | `TRAFFIC_STATS_RETENTION_INTERVAL_MINUTES` (6 h) | Purge `traffic_dest_stats` plus vieux que `TRAFFIC_STATS_RETENTION_DAYS` (90 j) en **batches** (`DELETE … WHERE id IN (SELECT id … LIMIT n)`, jamais une grosse transaction). Groupe scheduler **fast**. La collecte elle-même tourne dans le container **`netflow-collector`** (hors APScheduler). **NB : `device_metrics` a enfin la sienne depuis le 2026-09-25** (`device_metrics_retention_job`), une fois sa consommation reprise par le résumé quotidien. |
| `lr_latency_retention_job` | `LR_METRIC_HISTORY_RETENTION_INTERVAL_MINUTES` (6 h) | Purge `lr_metric_samples` plus vieux que `LR_METRIC_HISTORY_RETENTION_DAYS` (30 j) en **batches** (`DELETE … WHERE id IN (SELECT id … LIMIT n)`, jamais une grosse transaction). Groupe scheduler **fast**. Même forme que `traffic_stats_retention_job` |
| `client_broadcast_job` | `CLIENT_BROADCAST_INTERVAL_SECONDS` (60 s) | Vide la file du **Message aux clients** (`client_broadcast_service.process_queue`) : un message WhatsApp à la fois vers chaque numéro en attente, espacés de `CLIENT_BROADCAST_DELAY_SECONDS`, **un commit par message** (un redémarrage ne renvoie rien, au pire le message en vol). Chaque passage s'arrête à intervalle − 10 s : un envoi d'une heure se découpe en tours d'une minute et reprend seul. L'envoi suivant et son statut sont **relus avant chaque message** → « Arrêter » prend effet au message suivant. Rien en file = une requête. Groupe **fast** (HTTP + attente async, rien qui dispute le CPU au ping infra) |
| `site_topology_sync_job` | **Cron quotidien `TOPOLOGY_SYNC_HOUR`:30 UTC** (défaut 07:30) + **1× au démarrage** | Rapatrie le **câblage inter-sites** (`GET /data-links` + `/devices` + `/sites`) dans la table **`site_links`** → alimente `/topology`. Avant ce job, la page interrogeait le contrôleur **à chaque affichage** (~1300 équipements + ~1400 sites + ~1300 liens) et son `refreshInterval` le rejouait **toutes les 2 min**. Ne touche **pas** à la santé des liaisons (lue en direct). Remplacement intégral de la table, **sauté si aucune liaison n'est résolue** (anti-purge). Gated `TOPOLOGY_SYNC_ENABLED`. Groupe **heavy**. Voir **Topologie inter-sites** |
| `switch_snmp_poll_job` | `SWITCH_SNMP_INTERVAL_SECONDS` (60 s) | **Métriques SNMP des SWITCHES** (état/vitesse de chaque port, compteurs, lien fibre) → règles `switch_port_down`, `switch_port_speed_low`, `fiber_link_down`. Groupe scheduler **`poll-switch`**, dans son **conteneur dédié** `scheduler-poll-switch`. ⚠️ **Séparé pour une raison vécue** : les switches partageaient le tour des ~100 radios et, leur collecte étant la plus lente (28 ports), ils étaient traités **EN DERNIER** — tout incident amont les privait de leur écriture. Constaté le 2026-08-11 : **14 h sans une seule métrique de switch**, donc ces trois alertes aveugles, pendant que le job « tournait » normalement pour les radios. Le parc n'en compte qu'une quinzaine : un tour dure quelques secondes. |
| `switch_port_mapping_job` | `SWITCH_PORT_MAPPING_INTERVAL_MINUTES` (60 min) + **1× au démarrage** | Détecte **quel équipement supervisé est câblé sur quel port** et écrit `devices.uplink_switch_id/_port` — la source de vérité de « quels ports surveiller » pour `snmp_poll_job`. **2 sources dans l'ordre** : (1) les **data-links du contrôleur UISP** (`portN`/`0/N`, la seule qui fonctionne sur notre matériel — 1 appel API pour tout le parc, index **vérifié** contre l'`ifDescr` du switch), (2) la **FDB BRIDGE-MIB** en fallback, **uniquement** sur les switches qu'UISP ne couvre pas. Contrôleur injoignable = WARNING, la passe FDB et les attributions en base survivent. Groupe **heavy**. Voir **Surveillance des ports de switch** |
| `uisp_sync_job` | **Cron quotidien `UISP_SYNC_HOUR`:00 UTC** (défaut 07:00 ; Mauritanie GMT → 07:00 locale) + **1× au démarrage** (`next_run_time=now` → import dès le déploiement) | **Désactivé par défaut** (`UISP_SYNC_ENABLED=false`). Importe les équipements d'**infra** (Rocket LTU/airMAX role=ap, switches `uisps`/blackBox, UISP Power `uispp`, AF60* P2P) depuis `GET /nms/api/v2.1/devices` du contrôleur UISP. Mapping `classify_device(type, role, model)` ; identité = **MAC** (sinon IP, sinon (type,nom)). Met à jour **name/IP/site(location)** ; pose les **creds par convention famille/site à la création** (jamais d'écrasement). **Abonnés (LTU-LR/LiteBeam station)** : ignorés par l'import **infra**, mais importés dans `lrs` par `sync_uisp_stations` (après l'infra) si `UISP_STATION_SYNC_ENABLED` — apporte le mode routeur/bridge + statut UISP (colonnes `uisp_*` seules, identité MAC, AF60 exclus, **roster complet**) pour que `/access` reste complet même Rocket/LR down. **Infra : aucun delete**, mais une **rétrogradation** possible — un `ptp_litebeam` que UISP donne désormais abonné (`sta-ptmp`) devient un `lr` avant la passe stations (cf. **Un équipement d'infra redevenu abonné** ; jamais un AF60). **Stations : suppression des LR issus de UISP (`uisp_synced_at` renseigné) absents du roster** (déprovisionnés dans UISP), même bloqués ; jamais les clients radio-seuls ; passe sautée si roster vide. Voir `uisp_sync_service`. |
| `flap_detection_job` | `FLAP_CHECK_INTERVAL_MINUTES` (10 min) | Détecte les équipements d'**infra instables** (flapping). Compte par device les **incidents de disponibilité** (`AVAILABILITY_ALERT_TYPES`, conservés en DB après résolution) avec `detected_at` sur les dernières `FLAP_WINDOW_HOURS` ; au-delà de `FLAP_THRESHOLD_24H` (3) → ouvre `device_flapping` (critique → WhatsApp), résout sinon. **UISP Power exclus** (`device_type=="uisp_power"` filtré dans la requête : leurs up/down sur coupure secteur sont normaux). Infra-only par nature (un LR down n'est jamais un incident). |
| `network_latency_aggregate_job` | `NETWORK_LATENCY_CHECK_INTERVAL_MINUTES` (**1440 min = 24 h**) | **Contrôle quotidien** réseau-wide : part des LR `up` dont le dernier `lr_latency_ms` ≥ seuil latence 100 ms (`lr_health_service.network_latency_summary`, réutilise `_fetch_latest_latency`). Si > `NETWORK_HIGH_LATENCY_PCT` (20%) et échantillon ≥ `NETWORK_LATENCY_MIN_SAMPLE` (10) → **message WhatsApp direct** (PAS un incident : un Incident exige un device_id). **Pas de flag/rétabli** : rapport quotidien qui n'envoie que si la condition est remplie. |
| `rocket_saturation_report_job` | **Cron quotidien `ROCKET_SATURATION_REPORT_HOUR`:00 UTC** (défaut 07:00 ; Mauritanie GMT → 07:00 locale) + **1× au démarrage** (`next_run_time=now` → rapport dès le déploiement) | **Rapport PDF quotidien** des **Rockets saturés** envoyé en **document WhatsApp**. Réutilise `network_capacity_service.get_network_capacity` ; un Rocket est saturé quand ses **clients installés supervisés ≥ capacité max** (hors supervision exclus, cf. `/capacity`). `saturation_report_service` génère le PDF (lib `fpdf2`, tableau Site/Rocket/Famille/Clients/Max/Charge/Largeur, trié par charge décroissante), `whatsapp_service.send_whatsapp_document` l'upload en base64 sur Ultramsg `/messages/document`. **Envoi systématique** (même si liste vide = PDF « aucun saturé », caption ✅), contrairement à la latence. Gated `ROCKET_SATURATION_REPORT_ENABLED`. Groupe scheduler **fast** (léger, pas de SSH). Dépend des clients installés → nécessite `UISP_STATION_SYNC_ENABLED`. |
| `site_infra_report_job` | **Cron quotidien `SITE_INFRA_REPORT_HOUR`:00 UTC** (défaut 07:00) + **1× au démarrage** (`next_run_time=now`) | **Rapport PDF quotidien** de la **capacité infra par site** envoyé en **document WhatsApp**. `site_infra_service` compte par `site` (colonne dénormalisée) les équipements d'infra **Rockets + AF60 + PTP LiteBeam** (`INFRA_COUNTED_TYPES` ; **exclut switches, UISP Power, LR clients**) et calcule la marge vs `SITE_INFRA_MAX` (14) : **+N** places libres / **-N** dépassement. PDF via `fpdf2` (tableau Site/Équip./Max/Marge, dépassements en rouge, triés dépassement d'abord). **Envoi systématique** (caption ✅ si aucun dépassement). Gated `SITE_INFRA_REPORT_ENABLED`. Groupe scheduler **fast**. La même donnée est exposée par `network_capacity_service` → `/network-capacity` (clé `infra`) → section « Capacité infra par site » de `/capacity`. |

#### Surveillance des ports de switch — quel équipement sur quel port (2026-07-30)

Les deux règles de port (`switch_port_down`, `switch_port_speed_low`) **n'ont
jamais pu se déclencher sur aucun switch**, depuis le début. Elles étaient
gardées par `if port_idx > 0` avec `port_idx = uisp_switches.rocket_port_index`
— une colonne qu'**aucun code ne renseignait** (ni le sync UISP, ni la
découverte, ni un formulaire) : NULL partout, donc garde toujours fausse, donc
ni le contrôle DOWN ni le contrôle « UP mais sous 1 Gb/s » n'ont jamais été
évalués. Les deux types sont pourtant dans `WHATSAPP_ALERT_TYPES` : le canal
était prêt, la mesure aussi (`port_N_up` / `port_N_speed_mbps` étaient collectés
à chaque cycle SNMP) — seule la **désignation du port** manquait.

**Remplir la colonne à la main n'aurait pas suffi** : un site porte jusqu'à
`SITE_INFRA_MAX` (14) équipements infra derrière un seul switch, et une colonne
ne peut désigner qu'un port. On ne désigne donc plus : **on détecte le câblage**.

##### Comment (`switch_port_service` + `snmp_service.resolve_mac_ports`)

La table d'apprentissage MAC du switch (**BRIDGE-MIB**) dit sur quel port chaque
MAC a été apprise, et on connaît déjà la MAC de chaque équipement supervisé
(c'est son **identité** — cf. découverte / sync UISP). Le croisement donne
`port → équipement` pour tout port qui porte quelque chose qu'on supervise.
Résultat écrit sur `devices.uplink_switch_id` / `uplink_switch_port` /
`uplink_detected_at` (migration `ee5f6a7b8c9d`, FK `ON DELETE SET NULL` —
supprimer un switch ne doit pas cascader sur les Rockets qui y sont branchés).
`uplink_switch_port` est un **ifIndex IF-MIB**, la même numérotation que les
métriques `port_N_*` — sinon la détection désignerait un port que le poll ne
mesure pas.

- **GET ciblés, pas un walk** : la FDB d'un switch de site contient **toutes**
  les MAC clientes bridgées à travers les Rockets (des milliers de lignes, un
  aller-retour GETNEXT chacune). Comme la FDB est indexée **par** la MAC et
  qu'on sait lesquelles nous intéressent, c'est **1 GET par MAC connue**
  (~14 pour un site complet). Un walk **borné** (`_FDB_WALK_MAX_ROWS=2000`) ne
  sert que de repli quand rien ne résout (FDB exposée en Q-BRIDGE sur un VLAN
  qu'on ne devine pas) — il distingue « firmware muet » de « aucune de nos MAC
  derrière ce switch ».
- **Deux dispositions de table**, dans l'ordre : `dot1dTpFdbPort` (indexée par
  les 6 octets de MAC) puis `dot1qTpFdbPort` (indexée `<vlan>.<MAC>`, essayée
  sur **VLAN 1**, le VLAN de management non taggé dans l'immense majorité).
- ⚠️ **`dot1dBasePort` n'est PAS l'ifIndex** : les deux tables rendent un numéro
  de port de bridge, traduit par `dot1dBasePortIfIndex`. Traduction
  indisponible ⇒ on garde le numéro tel quel (identiques sur la plupart des
  switches) ; une erreur ne peut que mal attribuer un port, ce que les
  garde-fous d'ambiguïté ci-dessous écartent.
- **Périmètre = le site du switch** (`Device.site`), équipements avec MAC, types
  `CABLED_DEVICE_TYPES` (Rockets, AF60, PTP LiteBeam, UISP Power, switches).
  **Les LR sont exclus** : ce sont des radios abonnées joignables par les ondes,
  jamais câblées à un switch de site — et il y en a ~1000, ce qui ferait
  exploser le budget de GET. Un switch **sans site** est sauté : périmètre
  indéterminable.

##### La règle à ne pas casser : une attribution ne s'efface jamais sur une absence

Un switch **fait vieillir une MAC hors de sa FDB en quelques minutes** après que
le port est tombé. Donc « la MAC a disparu » et « le lien vient de mourir » sont
**la même observation** — et la seconde est exactement le moment où l'alerte doit
partir. Effacer sur absence rendrait la fonctionnalité aveugle au seul instant
qui compte. Une attribution n'est écrasée que par une **observation positive plus
récente** (l'équipement a répondu sur un autre port, ou derrière un autre
switch). Même logique au niveau du switch : un switch **injoignable** (filtré sur
`status == "up"`) n'a rien à dire ce tour-ci, ses attributions restent intactes.

**L'exception est aussi une preuve positive** : un port derrière lequel le switch
annonce **plusieurs** équipements supervisés est un **uplink ou un switch
chaîné**, pas le port de l'un d'eux — nommer l'un des deux enverrait l'opérateur
au mauvais équipement (et, sur une chaîne, vers un port qui n'est même pas dans
ce switch). Ce port est donc **non attribué**, et une attribution antérieure y
est **effacée** : ici le switch affirme activement quelque chose, il ne se tait
pas.

##### Interactions

- **`fiber_port_index` est exclu** de l'attribution : le lien fibre a déjà sa
  règle dédiée `fiber_link_down`, le surveiller deux fois double-alerterait.
- **`max_ports` est relevé automatiquement** si un équipement est prouvé
  **au-delà** de la plage scannée (plafond `MAX_PORT_INDEX=64`) : sinon
  `port_N_up` n'est jamais collecté et le port reste **invisible** — le trou
  exact qui avait caché le SFP fibre à l'index 25.
- **`rocket_port_index` reste un override manuel**, désormais utile : renseigné
  automatiquement **seulement** s'il est NULL **et** qu'il n'y a qu'**un seul**
  Rocket derrière le switch (sinon la valeur serait arbitraire) ; **jamais
  écrasé** s'il a été saisi, et évalué **en plus** des ports auto-détectés (il
  vaut même sans aucune MAC apprise).

##### Forme de l'alerte (changée)

Un incident **par switch et par type** (la déduplication porte sur
`device_id + alert_type`), listant **tous** les ports fautifs **et l'équipement
câblé sur chacun** : « 2 port(s) DOWN sur SW-AT1 — port 3 (Rocket AT1-Nord) ;
port 7 (UISP Power AT1) ». Les deux types sont ajoutés à
`_DESCRIPTION_ALERT_TYPES` (`alert_formatter`) pour que la **description passe
dans le message WhatsApp** : les champs structurés ne nomment que le switch, ce
qui n'est pas actionnable sur une unité 24 ports.

- `port_N_up` absent (hors plage de scan, ou pas de réponse) ⇒ **rien n'est
  affirmé**, ni ouverture ni résolution.
- **`ifSpeed = 0` est ignoré** (les cages SFP le font) : un débit **inconnu**
  n'est pas un débit **dégradé**.

##### ⚠️ VERDICT TERRAIN 2026-07-30 : inapplicable sur les switches UISP

Mesuré sur le parc réel, la détection **ne trouve rien** (16 switches, **0 port
attribué**) — et le code n'est pas en cause. Deux constats indépendants, chacun
vérifié sur le matériel :

1. **Les switches UISP n'implémentent pas BRIDGE-MIB.** Tout le sous-arbre
   `1.3.6.1.2.1.17` répond `NoSuchObject` : ni `dot1dBaseNumPorts`, ni
   `dot1dTpFdbPort`, ni `dot1qTpFdbPort`, ni `dot1dBasePortIfIndex`. Le MIB privé
   Ubiquiti (`1.3.6.1.4.1.41112`) est **absent aussi**. Le SNMP fonctionne
   parfaitement par ailleurs (`sysDescr`, `sysName`, 36 `ifDescr`) : ces firmwares
   n'exposent **que IF-MIB**. Vérifié sur les **deux** familles du parc —
   `UISP Switch` (`at1-uisp-s-a1d`, 10.135.2.108) et `UISP Switch Pro`
   (`ct1-uisp-s-pro-65a` 10.135.2.31, `arf1-uisp-s-pro-409` 10.135.2.209) — donc
   ce n'est pas une généralisation depuis un seul équipement.
2. **Le switch n'émet pas de LLDP/CDP**, donc la radio ne peut pas apprendre son
   port par le câble. Vérifié en capturant 45 s sur `eth0` d'une Rocket LTU
   (10.135.144.1, `aflturocket v2.4.1`) : `tcpdump 'ether proto 0x88cc or ether
   dst 01:00:0c:cc:cc:cc'` rend un pcap de **24 octets = son en-tête, zéro
   trame**. Le firmware LTU n'a d'ailleurs aucun démon LLDP (`lldpcli`/`lldpctl`/
   `lldpd` absents ; `system.cfg` porte `discovery.cdp.status=disabled`).

Le mot du câblage n'est donc **ni dans le switch, ni sur le câble**. La détection
par FDB est **conservée en fallback** (elle est correcte, et ne coûte plus rien
puisqu'elle ne tourne que sur les switches qu'UISP ne couvre pas) pour un futur
switch d'un autre fabricant qui exposerait BRIDGE-MIB.

##### La source qui marche : les data-links du contrôleur UISP

`GET /nms/api/v2.1/data-links` — **UISP connaît le câblage** (ses propres agents
le rapportent). Le bout switch d'un lien `ethernet` porte le numéro de port :

```
device: "TS1-UISP-S 5C5"  role=switch
interface: name="port6"  deviceName="0/6"  description="EST"  currentSpeed="1000-full"
```

`switch_port_service.detect_from_uisp` est donc la **source PRIMAIRE**, et
`fetch_data_links()` était déjà là (utilisé par le sync des stations). Un seul
appel couvre tout le parc. Mesuré le 2026-07-30 : **151 liens `ethernet`**, dont
**121 exploitables** sur les 17 switches UISP.

⚠️ **Trois formes de nom de port, une seule digne de confiance** :

| Forme | Nb | Matériel | Décision |
|---|---|---|---|
| `portN` + `deviceName` `0/N` | 121 | switches **UISP** | **exploitée** : `N` = ifIndex |
| `ethN`, `deviceName` absent | 13 | switches **UniFi** (`HQ-USW`, `Linskis`, `SNDE-LinkSys`) | **refusée** |
| `sfp+N` | 1 | `USW-Pro-Aggregation` → Edge router | hors parc |

Le refus des `ethN` n'est pas de la prudence gratuite : **l'indexation UniFi n'est
pas déductible du payload**, et le payload se contredit sur un même switch —
`eth0` y est libellé `port1` (base 0) mais `eth14` est libellé `port14` (base 1).
Deviner ferait **nommer le mauvais port physique dans une alerte critique**. On
journalise en WARNING et on n'attribue pas.

**La numérotation est VÉRIFIÉE, pas supposée** : chaque index attribué doit
répondre à `ifDescr` sur le switch (`snmp_service.fetch_if_descrs`), donc être un
vrai ifIndex, dans la même numérotation que les métriques `port_N_*`. Distinction
qui compte : un switch qui ne répond à **aucun** index est *muet* → on garde ses
attributions (stickiness) ; un switch qui répond mais **nie un index précis** →
cette attribution-là est refusée (`rejected_ports`, WARNING). C'est ce qui
transforme une hypothèse sur le nommage UISP en contrôle.

⚠️ **La question des cages SFP est sans objet** : aucun switch UISP n'a
d'équipement au-delà de `port18`. Les `TenGigabitEthernet` (ifIndex 25-28)
portent la fibre vers du matériel que UISP ne gère pas — donc aucun data-link —
et c'est déjà couvert à la main par `fiber_port_index`.

⚠️ **Les libellés de port UISP ne sont PAS fiables et ne servent à rien ici** :
`CT1-UISP-S-Pro port2` est étiqueté « SUD » alors qu'il porte `A2-CT1-EST`. Ils
n'entrent ni dans l'identification (qui est la **MAC**, des deux côtés, comme
partout dans le projet) ni dans les messages d'alerte — un libellé faux enverrait
l'opérateur au mauvais mât.

**Liens ignorés** : un lien dont **zéro** bout est un de nos switches (AF60 câblé
direct à un Rocket, 16 cas) et un lien dont **les deux** bouts sont nos switches
(uplink inter-switch : chaque bout est une affirmation valable, mais un device n'a
qu'une colonne d'uplink, donc choisir serait arbitraire).

##### Les ports d'UISP Power sont mappés mais JAMAIS surveillés

`UNWATCHED_DEVICE_TYPES = ("uisp_power",)`. Le port de management d'un UISP Power
est du **Fast Ethernet** : 100 Mb/s est sa vitesse **nominale**, pas une
dégradation. Mesuré sur le parc le 2026-07-30 : **11 des 13 ports sous le
gigabit étaient des UISP Power** — la règle aurait alerté en permanence sur du
matériel sain et **enterré les 4 vraies trouvailles** (`A2-AT2-SUD1`,
`A2-NR1-NORD`, `A2-SM1-OUEST`, `F60 CT1-NR1` bloqués à 100 Mb/s alors qu'ils
devraient être en gigabit). Son port qui tombe n'a pas besoin de règle non plus :
l'équipement cesse alors de répondre au ping et `device_unreachable` le couvre —
le même raisonnement qui a retiré `uisp_power_unreachable` pour éviter le doublon.

Le câblage reste **enregistré** (`devices.uplink_switch_port` est renseigné, donc
l'opérateur voit ce qui est sur chaque port) ; seule la **surveillance** est
retirée. Le chokepoint unique est `switch_port_service.watched_ports` : y exclure
un type le sort des règles sans effacer l'information. Ces ports sont aussi hors
du relevé automatique de `max_ports` (on n'élargit le scan que pour des ports
qu'on évalue).

##### ⚠️ Le refus d'un index doit être robuste, il ne l'était pas

`fetch_if_descrs` fait **2 tentatives** par index, pas une. `_snmp_get` envoie un
seul datagramme (`retries=0`) et ces switches **perdent des requêtes SNMP** :
constaté sur TJN1, où `ifDescr.1` est resté sans réponse pendant que ses voisins
répondaient, et où une métrique de port manquait au passage suivant. Comme une
réponse muette **REFUSE** une attribution, un seul paquet UDP perdu suffisait à
écarter un port légitime (`A2-TJN1-EST`, `A2-KS1-EST` au 1er essai). Un index qui
n'existe vraiment pas répond « rien » instantanément deux fois : le coût du retry
ne tombe que sur les trous réels.

##### Avant de compter dessus : le contrôle à blanc

```bash
dc exec backend python scripts/detect_switch_ports.py                  # DRY-RUN, 2 sources
dc exec backend python scripts/detect_switch_ports.py --source uisp    # data-links seuls
dc exec backend python scripts/detect_switch_ports.py --source fdb     # SNMP seul (muet ici)
dc exec backend python scripts/detect_switch_ports.py --apply          # écrit vraiment
```

Le script **n'écrit rien sans `--apply`** et affiche, pour chaque port trouvé,
l'état et la vitesse **lus en SNMP à l'instant** — c'est-à-dire exactement ce qui
alerterait une fois le job actif. À lancer **sur un vrai switch avant de
déployer** : le support BRIDGE-MIB dépend du firmware, et un port légitimement à
100 Mb/s apparaît ici en clair plutôt qu'en critique WhatsApp à 3 h du matin. La
logique vit dans le **service** (le job et le script appliquent la même règle —
un job ne peut pas importer depuis `scripts/`).

#### Topologie inter-sites — le maillage des backhauls (2026-08-04)

`site_topology_service` + `/network-topology` + page `/topology`. Complète la
topologie **intra-site** (composant `SiteTopology`, sur `/sites`) : ici c'est le
niveau au-dessus, quel site est raccordé à quel autre.

**La donnée n'existe pas chez nous.** On connaît le `site` de chaque AF60 et de
chaque PTP LiteBeam, jamais **quel AF60 parle à quel AF60**. Le contrôleur le
sait (ses agents le rapportent) et le publie sur `GET /nms/api/v2.1/data-links` —
la même source que le câblage des ports de switch, qui n'en retient que les liens
`ethernet`. Les liens **radio** de la même réponse portent nos backhauls.

##### ⚠️ Deux fraîcheurs, deux chemins — la règle centrale

| | Cadence | Source |
|---|---|---|
| **Câblage** (qui est relié à qui) | **1×/jour** (`site_topology_sync_job`) | UISP → table **`site_links`** |
| **Santé** (statut, capacité, potentiel) | **à chaque affichage** | notre base (`devices`/`device_metrics`) |

`sync_site_links` est le **seul** code du module qui parle au contrôleur.
`get_site_topology` sert la page **sans aucun appel à UISP**.

Ce n'est pas une optimisation tardive, c'est la nature de la donnée : un backhaul
est posé quelques fois par an, alors que la santé d'une liaison change en
permanence. **Ne jamais figer la santé dans `site_links`** — ce serait afficher
l'état d'hier comme celui de maintenant. Et ne jamais remettre la page en lecture
live : avant ce découpage, chaque ouverture d'onglet téléchargeait ~1300
équipements + ~1400 sites + ~1300 liens, et le `refreshInterval` de la page le
**rejouait toutes les 2 minutes** sur un onglet oublié.

⚠️ **La page A un `refreshInterval` (60 s) depuis le 2026-08-17**, et l'ancienne
consigne inverse est caduque. Elle disait « celle-ci affiche du câblage, pas des
métriques vivantes » — ce n'est plus vrai : avec les **Routes vers Internet**, le
panneau porte la charge de chaque liaison et la marge qui reste, sur lesquelles
l'opérateur décide. Une marge figée sur l'état d'il y a une heure serait pire que
pas de marge du tout. **60 s et pas plus vite** : c'est la cadence du poll AF60
(`scheduler-poll-af60`), donc rafraîchir davantage relirait les mêmes valeurs.
L'inquiétude d'origine ne s'applique plus — elle portait sur une page qui
appelait le CONTRÔLEUR à chaque affichage, alors que tout vient désormais de
notre base.

Pourquoi une table plutôt qu'un cache : les data-links désignent leurs extrémités
par l'**id UISP de l'équipement**, id qu'on ne stocke pas — résoudre un lien exige
donc `/devices`. On stocke le résultat résolu (les **MAC** des deux bouts, notre
identité partout ailleurs), pas la réponse brute.

⚠️ **Remplacement intégral de la table à chaque sync**, et c'est correct **ici** :
contrairement à la FDB d'un switch (où l'absence d'une MAC et la chute du port
sont la même observation), UISP **ne retire pas** un lien qui tombe — il le
rapporte `state="disconnected"` (vérifié sur CT1↔SK1 en panne). Une absence
signifie donc « dé-provisionné », pas « down ». **Garde-fou** : un fetch qui ne
résout **aucune** liaison ne vide **pas** la table (un payload vide serait sinon
lu comme « plus aucun backhaul » et effacerait toute la topologie — même leçon
que la passe de suppression du sync des stations).

##### Ce qui fait qu'une arête existe

Un data-link dont les deux bouts se résolvent sur deux **sites d'infra
différents**. Trois précisions portent tout le résultat :

- **Un site d'infra est un site qui PORTE de l'infra** — au moins un équipement
  que `uisp_sync_service.classify_device` reconnaît (le classificateur unique du
  projet, réutilisé et jamais recopié). ⚠️ **Le filtre `ucrm.client` seul ne
  suffit pas** : mesuré le 2026-08-04, **deux sites d'abonnés ont été créés à la
  main dans UISP sans rattachement CRM** (« Haydara, Ousmane », « El id, Mohamed
  fall »). Ils passaient donc pour de l'infra — le premier s'affichait comme un
  **site enfant de SK1** alors que le lien est un banal AP↔abonné, le second comme
  un site d'infra orphelin. (Ces deux lignes sont par ailleurs une anomalie de
  gestion : un abonné sans lien CRM est un abonné **potentiellement non facturé**,
  même famille que la section « absents de UISP » de `/access-diagnostics`.)
- **Le type de lien n'est PAS un filtre.** **3 des 5 liaisons du HQ sont en
  `ethernet`** (fibre vers ARF1, AT1, CT1) : filtrer sur `wireless` amputerait le
  graphe de sa racine.
- **L'identité est la MAC** des deux côtés, jamais le nom.

##### ⚠️ Le graphe N'EST PAS un arbre — layout en couches obligatoire

Mesuré sur le parc : **17 sites, 19 liaisons, dont 2 hors arbre** (`SK1↔CT2` et
`KS1↔SM1`). Ce sont de vraies boucles de redondance — CT2 est joignable par PK1
**et** par SK1. Un rendu arborescent devrait en jeter une **sans le dire**. Le
service produit donc des **couches** (parcours en largeur : `sites[].depth`) et
rend les arêtes surnuméraires à part (`layout.extra_edges`), tracées en
pointillé. Ne jamais « simplifier » en arbre.

##### Routes vers Internet — la meilleure, et où ça sature (2026-08-17)

Puisque le graphe porte de vraies boucles, un site a souvent **plusieurs
chemins** vers la racine. `site_topology_service.internet_routes` les énumère
**tous**, les classe, et nomme sur chacun le maillon qui bride — clé `routes` de
`/network-topology`, rendue par `TopologyRoutesPanel` au clic sur un site.

⚠️ **CE QU'ON ÉNUMÈRE EST LE CÂBLAGE, PAS LE ROUTAGE.** Ni OSPF ni la table de
routage ne sont lus : une « route » est un chemin que le câblage **permet**, pas
une affirmation sur celui qu'emprunte le trafic. C'est écrit jusque dans le
panneau — sans ça, l'écran se lit comme un diagnostic de routage.

##### Qui DÉCIDE, et qui subit

Distinction structurelle, portée par `role` / `exits` / `decider` :

* un site à **plusieurs sorties** vers la racine **arbitre** (`decider`) ;
* un site à **une seule** ne choisit rien (`child`) : il remet son trafic au site
  du dessus. VEL1 n'a que TS1 — lui annoncer « 3 routes » lui prête un choix
  qu'elle n'a pas, ses chemins sont ceux de TS1. Le panneau renvoie donc vers son
  **décideur**, le premier site en amont qui a un vrai choix : c'est là qu'on
  agit. Mesuré : **10 décideurs, 6 enfants**, dont NR1 et SNDE accrochés
  directement à la racine — aucun décideur en amont, personne ne peut les
  rerouter.

⚠️ **Une SORTIE n'est pas une liaison voisine** : c'est le premier saut d'un
chemin qui MÈNE à la racine. TJN1 est voisin de DN1 mais c'est un cul-de-sac ;
les compter ferait passer des enfants pour des décideurs (erreur commise puis
corrigée le 2026-08-18).

##### Le verdict est un DÉBIT, jamais un pourcentage

Pour chaque saut radio, à partir de sa **dernière valeur en base** (écrasée à
chaque poll — aucun équipement n'est interrogé, aucun historique n'est lu) :

```
plafond = trafic ÷ (occupation / 100)        marge = plafond − trafic
```

⚠️ **Surtout pas `capacité − trafic`** : sur un lien TDD, `total_capacity_mbps`
est la MOYENNE des deux sens, la soustraire d'un `dl + ul` est faux
dimensionnellement — la même erreur qui rendait 120 % d'occupation. Contrôle qui
rassure : sur `CT1↔SK1`, la projection rend **1500,7** quand le firmware annonce
**1501,0** — deux sources indépendantes qui se recoupent.

⚠️ **Sous `ROUTE_MIN_OCCUPANCY_FOR_PROJECTION` (5 %), aucune projection** : un
trafic infime divisé par une occupation infime n'extrapole que du bruit, et un
lien VIDE se retrouvait désigné « point de saturation » avec un « pic 0 Mb/s ».

⚠️ **Le goulot est le maillon de plus petite MARGE, pas le plus occupé en %.**
Cas réel : sur la route TS1 d'ARF1, `DN1↔AT1` affiche 46 % et `ARF1↔TS1` 36 % —
c'est pourtant le second qui bride (1252 − 452 = **800** contre 1951 − 887 =
1064). D'où l'affichage en **jauge `porté / plafond`** dans la chaîne : le
pourcentage seul rendait le verdict invérifiable à l'écran.

**Meilleure route = la plus grande marge restante** (décision opérateur). Le
nombre de sauts ne départage qu'à égalité. `down` disqualifie ; `degraded` non —
l'occupation intègre déjà la capacité réduite, le repénaliser compterait deux
fois. Une liaison redondante = **un** saut.

##### La FIBRE ne se juge pas comme la radio

Les trois dorsales du HQ (ARF1, AT1, CT1) sont en fibre : la seule question est
« up, et du trafic passe ». Pas d'occupation, pas de plafond à comparer. Un saut
fibre ne porte **jamais** le goulot et ne compte **pas** comme un trou de mesure
(`coverage` se calcule sur les sauts RADIO seuls) — les compter « non mesurés »
faisait afficher « départage impossible » sur les trois sites de la dorsale. Un
chemin **tout en fibre** (`radio_hop_count == 0`) est la meilleure route
possible, sans discussion. Une dorsale debout mais **inerte** est signalée
(`fibre_idle_hops`) sans être disqualifiée.

##### Une fibre coupée — le trou que rien ne voyait

⚠️ **Une fibre coupée ne rend PAS ses switches injoignables** : le site reste
atteignable par sa radio de secours, les deux bouts répondent au ping, et la
dorsale morte continuait d'être désignée « meilleure route ». `fibre_cut_edges`
relit donc le port SFP (`port_N_up` sur `fiber_port_index`) — **la même métrique
que l'alerte `fiber_link_down`**, pour que la carte et l'alerte ne se
contredisent pas. On ne coupe que sur un DOWN **constaté** ; métrique absente =
pas de verdict.

⚠️ **Un lien coupé porte ZÉRO dans les deux sens** (`silence_dead_link`), et
zéro comme un FAIT (`traffic_mbps = 0`) là où l'occupation devient `null` — « rien
ne passe » n'est pas « on ne mesure pas ». Sans ça la dernière valeur survit à la
panne : `ARF1↔HQ` annonçait **18 645 Mb/s** sur une fibre coupée (compteur SNMP
qui reboucle), soit **×24 le possible physique** — sa branche entière ne produit
que 788 Mb/s. Une coupée n'est pas non plus une « dorsale inerte » : deux gestes
différents.

##### ⚠️ AUCUNE projection de bascule — ce serait un double comptage

Le réflexe est d'annoncer « après bascule ce maillon portera X » en additionnant
sa charge actuelle et le trafic du chemin coupé. **C'est faux, et physiquement** :
dès que la dorsale d'ARF1 tombe, elle ne porte plus rien et le trafic d'ARF1 est
**déjà** reparti par PK1 et TS1 — la mesure courante de ces liaisons contient
donc déjà ce qu'on voulait y ajouter. Après une coupure réelle, il n'y a rien à
projeter : la marge du secours a fondu toute seule, et elle se **LIT**. Verrouillé
par `test_no_failover_projection_is_ever_added`.

##### Rien n'est caché — on replie, on ne filtre pas

`internet_routes` rend **toutes** les routes trouvées ; c'est le RENDU qui replie
au-delà de 3 derrière « Voir les N autres ». Deux règles de filtrage ont été
écrites puis retirées (un chemin par point de rupture, une seule route coupée) :
l'intention se défendait, mais la décision n'appartient pas au backend — un
chemin replié se déplie, un chemin absent de la réponse, non. Il en reste le
**classement** et l'annotation `same_bottleneck_as`, qui dit qu'un chemin cède au
même endroit qu'un autre au lieu de le supprimer.

**Bornes rapportées, jamais silencieuses** : `ROUTE_MAX_HOPS` (**12**),
`ROUTE_MAX_EXPANSIONS` (5000 dépilages), `ROUTE_KEEP` (12, garde-fou de taille de
réponse) → `found`/`kept`/`truncated` + `stats.routes_truncated_sites`.
⚠️ 12 sauts et non 8 : ce qui borne un chemin n'est pas la profondeur de l'arbre
(4) mais la longueur du plus long chemin **simple**, qui serpente dans les
boucles — **11 sauts** ici. À 8, l'énumération se coupait sur **6 sites sur 17**.


##### La racine ne se déduit pas

Le lien Internet→HQ **n'est pas un data-link** : le contrôleur ignore quel site
fait face à l'amont. La racine est donc un réglage (`TOPOLOGY_ROOT_SITE`, défaut
`A2 HQ`), avec repli sur le site de plus haut degré — et la réponse dit toujours
laquelle a servi (`root_source`), parce qu'un repli silencieux se lirait comme
une déduction.

##### Couleur d'une liaison = état des SITES, pas des radios (2026-08-04)

La page est volontairement **dépouillée** : le graphe et rien d'autre. Pas de
tuiles de comptage, pas de légende, pas de liste des liaisons — le détail d'un
lien est au **survol** du trait.

**Couleur** — cinq valeurs, dans cet **ordre de priorité strict** :

| # | Condition | Couleur |
|---|---|---|
| 1 | Site **ENTIÈREMENT** tombé (`is_down` = tous ses équipements d'infra `down`) | **rouge** |
| 2 | **Boucle de redondance** (`!is_tree_edge`) — chemin de secours, pas la dorsale | **gris** |
| 3 | **Fibre / cuivre** (`medium === "wired"`) | **bleu** |
| 4 | Radio debout mais **INERTE** (débit relevé sous `TOPOLOGY_TRAFFIC_MIN_MBPS`) | **jaune** |
| 5 | Radio qui écoule | **vert** |

⚠️ **Le rouge est en tête et doit y rester** : une panne ne doit jamais être
masquée par une couleur de support ou de rôle — une dorsale fibre coupée doit
crier, pas rester bleue. (Vérifié sur le parc : `HQ↔CT1` est fibre *et* rouge.)

##### Pastilles de PORT aux extrémités

Chaque extrémité de liaison porte une **pastille** à son point d'accroche : la
**vitesse négociée du port de switch** sur lequel l'équipement est câblé.
**Vert ≥ 1 Gb/s**, **jaune à 100 Mb/s**, **rouge sous 100**.

Ce n'est pas décoratif : le parc porte de vrais backhauls **bloqués à 100 Mb/s
alors qu'ils devraient être en gigabit** (`A2-AT2-SUD1`, `A2-NR1-NORD`,
`A2-SM1-OUEST`, `F60 CT1-NR1`, relevés le 2026-07-30). Une carte qui ne montre
que haut/bas ne peut pas le révéler.

Aucune requête nouvelle sur le terrain : le port vient de
`devices.uplink_switch_id/_port` (posé par `switch_port_mapping_job` depuis les
data-links) et la vitesse de `port_N_speed_mbps`, déjà relevée à chaque cycle
SNMP sur le switch. `_attach_uplink_port_speed` ne fait que croiser les deux.

⚠️ **Pas de port connu, ou `ifSpeed = 0` (cage SFP) ⇒ AUCUNE pastille.** Les
liaisons **fibre** sont exactement dans ce cas : leurs deux bouts sont des
switches, et l'uplink inter-switch n'est volontairement pas attribué (chaque bout
est une affirmation valable, mais un équipement n'a qu'une colonne d'uplink). Une
pastille grise « indéterminée » se lirait comme un diagnostic ; l'absence, non.
Sur une liaison **redondante**, c'est le port le **plus lent** qui est retenu —
c'est lui qui bride.

**Style** = le **support** : liaison **radio en tirets**, **fibre/cuivre en trait
plein** (`edges[].medium`, `wireless` seulement si TOUS les liens physiques le
sont — une liaison mixte compte comme filaire, le chemin cuivre étant le plus
capable). Les tirets ne distinguent plus les boucles (toutes radio) : c'est leur
**couleur grise** qui s'en charge.

⚠️ **`traffic="unknown"` est rendu VERT, jamais jaune.** **Jaune = « mesuré à
zéro », jamais « pas mesuré »** — la même règle que partout ici.

##### Débit d'une liaison FIBRE — dérivé des compteurs du port SFP (2026-08-11)

Un switch **n'expose aucun débit instantané** en SNMP, seulement des compteurs
cumulés (`ifHCInOctets`/`ifHCOutOctets`) — que `collect_switch_port_metrics`
relevait déjà en `port_N_rx/tx_bytes`. Les liaisons fibre, dont les **deux bouts
sont des switches**, restaient donc « non mesuré » alors qu'elles portent la
dorsale.

`snmp_poll_job` dérive maintenant le débit du port `fiber_port_index` par delta
de compteurs, via le **même** `_derive_throughput_from_counters` que le LiteBeam
M5 (qui n'a pas davantage de débit instantané). Vérifié sur `ARF1-UISP-S-Pro 409`
(10.135.2.209, port 25) le 2026-08-11 : deux cycles à 17 s donnent **445 Mb/s
descendant / 43 Mb/s montant**.

- ⚠️ **Clés `fiber_dl/ul_throughput_mbps` dédiées**, jamais `dl/ul_throughput_mbps` :
  sur un switch « le débit de l'équipement » ne veut rien dire (28 ports), alors
  que « le débit de son port fibre » est précis. Ça évite aussi de l'inscrire
  dans les courbes de `GRAPH_METRICS`.
- ⚠️ **Le SENS tombe juste sans effort** : sur un switch, `rx` est ce qu'il
  REÇOIT — exactement la convention des radios (`dl` = ce que l'équipement
  reçoit). `edge_traffic` ne fait qu'un **repli** `key` → `fiber_{key}`, et toute
  la lecture inter-sites reste inchangée. Une mesure directe l'emporte toujours
  sur le repli.
- ⚠️ C'est une **moyenne sur l'intervalle de poll** (60 s), pas un instantané —
  comme pour le M5. Suffisant pour distinguer « ça passe » de « ça ne passe pas ».
- Les deux clés sont dans **`GRAPH_METRICS`** : la fiche d'un switch fibre expose
  donc la **courbe d'historique** du backhaul (24 h / 7 j / 30 j ou plage de
  dates), au même titre qu'un LR ou un AF60. Le bouton « Plus d'infos » de
  `DeviceDetailModal` est ouvert au type `uisp_switch` ; sur un switch **sans**
  fibre il reste inoffensif, les onglets suivant `available_metrics`.
- ⚠️ **Seuls les sites dont `fiber_port_index` est renseigné** (AT1 p9, CT1 p25,
  ARF1 p25) produisent ces clés. Ailleurs la liaison reste honnêtement « non
  mesuré » — et rendue **verte**, jamais jaune.
- ⚠️ **`ifSpeed = 0` sur une cage SFP reste vrai** : ces extrémités n'ont
  toujours **aucune pastille** de port. C'est le **débit** qu'on gagne, pas la
  vitesse négociée.

Le débit retenu est le **maximum** des deux extrémités (`dl+ul`) : les deux bouts
décrivent le même lien, mais l'un peut n'avoir aucun relevé frais ; prendre le
maximum évite de déclarer inerte une liaison que l'autre extrémité voit passer.
Pour une liaison **redondante**, une branche qui écoule l'emporte — si une
branche passe, la liaison passe.

⚠️ **Un équipement HS ne met pas un site à terre.** Peindre en rouge les
liaisons d'un site qui fonctionne enverrait chercher une panne de backhaul là où
il n'y en a pas. La panne isolée reste visible : le compteur **« 14/1 »** sous le
nœud (part en panne en rouge), comme le fait le contrôleur, et le nom du site
passe en rouge quand il est entièrement tombé.

⚠️ **Conséquence assumée** : un backhaul dont la radio est tombée reste **vert**
tant que le reste de son site répond. Le trait ne porte plus cette information —
le compteur du nœud si.

⚠️ **Seuls les types d'INFRA sont comptés** (`INFRA_SITE_DEVICE_TYPES`). Les LR
portent le `site` de leur AP (le sync fait suivre le site au CPE) : les inclure
afficherait « 9 » comme « 87 », et un seul abonné éteint fausserait le compteur.
Un statut `unknown` n'est **pas** compté comme tombé — on n'affirme une panne que
sur constat.

Les notions de capacité et de plancher ci-dessous **restent calculées** (elles
alimentent `health` et l'infobulle) mais ne pilotent plus la couleur ; leur vue
dédiée est la section « Liaisons entre sites » de `/lr-health`.

##### Colorer une liaison : ce que la carte UISP ne sait pas faire

Les mesures viennent de **notre** poll (`total_capacity_mbps`,
`link_potential_pct`), et le verdict `degraded` est calculé **côté service**
contre les planchers réels — `af60_capacity_display_min_mbps` (1,95 Gb/s) et
`airmax_backhaul_capacity_min_mbps` (150 Mb/s), **les mêmes que**
`lr_health_service.get_site_link_health`. Une liaison est donc rendue dégradée
sur la carte **exactement quand** la section « Liaisons entre sites » la
listerait. Recopier un barème dans le frontend les ferait diverger au premier
ajustement de seuil.

⚠️ **Une liaison a DEUX bouts et ils ne répondent pas toujours tous les deux**
(mesuré : 6 liaisons radio sur 15 mesurées des deux côtés, 6 d'un seul, 3
d'aucun) :
- deux bouts mesurés → on retient le **pire** (un lien vaut son extrémité la plus
  dégradée) ;
- un seul → celui-là ;
- **aucun → `state="unmeasured"`, rendu NEUTRE (gris), jamais vert.** Un lien
  qu'on ne mesure pas n'est pas un lien sain — ce serait le mensonge le plus
  coûteux de la carte.
- Un bout **`down`** l'emporte sur tout : sa dernière capacité en base est stale
  et ne doit pas maquiller la panne (cas réel `CT1↔SK1`, où le F60 côté CT1 est
  down mais porte encore 3902 Mb/s).

Pour une liaison **redondante** (plusieurs radios entre les deux mêmes sites), on
remonte au contraire la **meilleure** branche : le trafic passe par celle qui
marche, une branche morte ne coupe pas la liaison. Règle inverse **à l'intérieur**
d'un lien, où les deux extrémités décrivent le même lien physique.

##### Contrôle en ligne de commande

```bash
dc exec backend python scripts/dump_site_topology.py            # lit la base, 0 appel UISP
dc exec backend python scripts/dump_site_topology.py --sync     # rapatrie d'abord le câblage
dc exec backend python scripts/dump_site_topology.py --root "A2 HQ"
dc exec backend python scripts/dump_site_topology.py --site "A2 CT2"   # ses routes
dc exec backend python scripts/dump_site_topology.py --json > topo.json
```

Le script imprime le **même graphe** que la page et nomme ce qui cloche. La
logique vit dans le **service** (l'API et le script appliquent la même règle — un
service ne peut pas importer depuis `scripts/`). **Par défaut il ne contacte pas
le contrôleur** ; `--sync` force le rapatriement, comme `POST /network-topology/sync`.

##### Cartographie des sites en Word — le plan qu'on imprime (2026-08-18)

`site_map_service` + `GET /network-topology/export/word` + bouton **« Carte
Word »** de `/topology`. Trois planches, **une ville par page A4** : les sites
posés à leur vraie place sur un fond de plan, les backhauls tracés entre eux.

⚠️ **Ce n'est pas une capture de la page.** Le graphe en couches et la carte
Google servent à *diagnostiquer* ; ce document sert à *montrer le réseau* à
quelqu'un qui n'a pas accès au superviseur. D'où le choix inverse sur presque
tout : couleurs tirées de la **nature** du lien (bleu plein = fibre/cuivre, vert
tireté = dorsale radio, ambre tireté = boucle de secours) et non de son état
vivant, aucun compteur, aucune légende — un plan de câblage, pas un tableau de
bord. L'état, lui, se lit sur `/topology`, où il change toutes les minutes.

##### Le fond de carte est EMBARQUÉ, jamais téléchargé

`data/maps/*.jpg` + `bounds.json` sont **commités** (~1,9 Mo d'imagerie
**satellite** Esri/Maxar, calque de repères Esri composé par-dessus pour les
grands axes et les noms de quartiers — sur de l'imagerie brute, ce sont eux qui
permettent de situer un site autrement qu'en reconnaissant la forme des toits).

⚠️ **Pourquoi pas Google Maps**, alors qu'on a une clé et qu'elle sert déjà aux
vues carte de `/topology` et `/map` : les conditions d'utilisation de Google
Maps Platform interdisent de **stocker** les tuiles, or tout ce module repose
sur un fond de carte **commité** et servi hors ligne. La clé Google reste le bon
outil là où elle est déjà employée — des pages vivantes où le navigateur du
visiteur appelle Google directement, ce qui est l'usage licencié. Le serveur de
prod est derrière le FortiGate et n'a pas d'accès Internet sortant garanti : un
export qui dépendrait d'un CDN de tuiles échouerait le jour où on en a besoin.
Régénération par `scripts/build_site_map_basemaps.py` depuis un poste connecté
(cache de tuiles local, `bounds.json` réécrit par le script — **jamais à la
main** : il lie la fenêtre géographique aux dimensions en pixels, et les
désaccorder pose les sites à côté de leur vraie place *sans que rien n'échoue*).

⚠️ **Contrepartie : le cadrage est FIGÉ.** Un site sans coordonnées, ou posé
hors de la fenêtre de sa ville, ne peut pas être dessiné — il est alors **NOMMÉ**
en fin de document (« Sites non représentés : … »). Même règle que les
`outliers` de la vue carte : un document qui omet un site sans le dire se lit
comme un réseau qui n'a pas ce site. C'est aussi le signal qu'il faut élargir la
fenêtre.

##### VERT = en service, ROUGE = programmé — le message principal de la carte

Deux populations sur les mêmes planches, et la couleur dit l'**état**, jamais la
ville (un code par ville obligerait à lire une légende pour comprendre l'essentiel) :

* **VERT** — les 17 sites de Nouakchott, relus dans la topologie à chaque
  export : coordonnées relevées, liaisons mesurées, donc un backhaul posé hier
  apparaît sans rien toucher.
* **ROUGE** — les **extensions programmées**, pas encore installées : 2 à
  Nouakchott (`NKTT NEW 1` à côté d'AT2, `NKTT NEW 2` dans la zone laissée nue derrière VEL1),
  3 à Nouadhibou, 2 à Rosso. Elles ne sont dans **aucune** de nos tables — c'est
  leur état NORMAL — et vivent dans la constante `_PLANNED`.

⚠️ **Jamais écrites en base.** Les y inscrire les ferait compter dans la
capacité du site, pinguer par `infra_ping_job`, et alerter en `device_unreachable`
— exactement le dégât décrit dans **Un équipement d'infra redevenu abonné**,
mais pour des mâts qui ne sont même pas montés.

⚠️ **Aucune liaison n'est inventée depuis un site programmé de Nouakchott** :
son raccordement n'est pas arrêté. Celles de Nouadhibou et Rosso, en revanche,
font partie du plan lui-même (réseaux à créer d'un bloc) et sont donc tracées.

Le jour où un site programmé est posé et enrôlé, il remonte en vert par le
chemin normal — et **il n'est pas dessiné deux fois** : `_plate_data` saute une
ligne de `_PLANNED` dont le nom est déjà en base, ce qui rend son retrait
facultatif plutôt qu'obligatoire (un oubli ne produit pas une carte fausse).

##### Les deux compteurs restent SÉPARÉS

`render_plates` rend `(installés, programmés)` par ville, et le titre de chaque
planche les nomme séparément (« Nouakchott — 17 en service · 2 programmés »).
Les additionner annoncerait comme parc en service des mâts qui n'existent pas.
Les deux paragraphes d'ouverture du document tirent leurs chiffres de là —
**jamais d'une valeur en dur** : un texte qui contredit sa propre carte ne serait
plus lu.

⚠️ Erreur commise puis corrigée le 2026-08-18 : `RSO-SUD` était placé **au sud
du fleuve Sénégal**, donc au Sénégal (« Rosso Sénégal » est l'autre ville, sur
l'autre rive). Verrouillé par `test_rosso_sites_stay_north_of_the_senegal_river`.

##### D'où vient Internet — écrit SUR le site, pas au bout d'un câble

Le site par lequel Internet entre porte un **anneau doré** autour de sa pastille
et deux lignes de plus dans son étiquette : `A2 HQ / SOURCE INTERNET / arrivée
nationale`, `NDB-CENTRE` et `RSO-NORD` / `SOURCE INTERNET` / `fibre optique
depuis Nouakchott`. Constante `_SOURCES`.

⚠️ **Ce n'est pas un câble vers un cartouche**, et c'est le point : l'arrivée
amont n'est **pas une liaison de notre réseau**, et lui donner un trait la
faisait ressembler à un de nos backhauls. C'est une **propriété du site**.

⚠️ **L'anneau est un canal visuel SÉPARÉ de la couleur de la pastille** : « en
service » et « source du réseau » sont deux faits indépendants, et les fondre
ferait que chacun masque l'autre — même raison que l'anneau de saturation sur
`/topology`.

⚠️ **C'est la seule chose que la carte affirme sans la tenir d'une mesure.**
Aucune table ne dit qu'un site est la tête de réseau : le lien amont n'est pas
un data-link, et le contrôleur ignore lui aussi quel site fait face à l'amont
(c'est exactement pourquoi `TOPOLOGY_ROOT_SITE` est un réglage). Fait
d'exploitation, écrit à la main, et signalé comme tel dans le module. Un nom de
site mal orthographié n'écrit **rien** — verrouillé par un test, sinon la seule
information non mesurée de la carte disparaîtrait en silence.

##### La langue du document est l'ANGLAIS

Tout ce que porte la carte et le document — titres, paragraphes, légende,
mentions « INTERNET SOURCE », noms de villes dans les bandeaux — est en
**anglais** (décision du 2026-08-18). ⚠️ Les commentaires et docstrings du code
restent en **français**, comme partout ailleurs dans le projet : ce sont deux
publics différents, et mélanger les deux dans un même fichier rend les deux
illisibles.

##### Légende et identité de marque

La légende est **publiée par le service** (`LEGEND` + `legend_entries()`) et
consommée telle quelle par la page comme par le document Word : deux légendes du
même dessin finiraient par se contredire au premier ajustement de couleur. Un
test vérifie qu'elle annonce bien les couleurs réellement tracées.

⚠️ **Le témoin montre la FORME réellement tracée, pas un aplat de couleur.** Une
liaison radio est dessinée en tirets de couleur sur un liseré blanc : sur la
carte on voit donc alterner du vert et du blanc, et le témoin de la légende le
reproduit. Il est posé sur une petite tuile sombre — sans elle, les segments
blancs seraient invisibles sur le fond clair du panneau.

L'identité est celle d'**A2 Connect** (relevée sur `a2connect.mr`) : charbon-vert
`#2c3c34` du sigle, vert-de-gris `#a7b9ad` du mot « Connect », or `#f9b524` de
l'accent — ce dernier sert précisément à marquer la source Internet.

⚠️ **Les couleurs FONCTIONNELLES de la carte ne suivent pas la marque.** Elles
doivent rester distinguables entre elles **et** sur de l'imagerie satellite
(sable, toits gris, eau) : bleu fibre, vert actif, ambre secours, rouge
programmé. La marque tient l'identité — cadres, titres, texte des étiquettes —
la sémantique tient la lecture.

##### Le placement des noms est AUTOMATIQUE, et il évite les traits

`_place_labels` essaie chaque nom sur **huit** positions autour de sa pastille
(quatre côtés + quatre diagonales) et retient la moins coûteuse.

⚠️ **Les diagonales ne sont pas du luxe** : le siège porte cinq liaisons plus
l'arrivée Internet, donc aucun des quatre côtés droits n'est libre — le solveur
prenait alors le moins mauvais, c'est-à-dire par-dessus le nom du voisin
(« A2 HQ » sur « A2 NR1 »).

⚠️ **Les trois gênes sont ramenées à la même échelle** (une fraction de la
surface du nom) avant d'être pondérées : sans ça les poids ne sont pas
comparables et le terme brut le plus grand décide seul. Le recouvrement d'un
**autre nom** pèse le plus lourd (deux noms superposés sont illisibles), devant
le trait de liaison (qu'on devine encore sous une étiquette) et la pastille.
Sans le terme « traits », tous les noms se posent à l'est et masquent
précisément les backhauls que la carte est là pour montrer.

Volontairement automatique et **pas** une table de réglages par site : un
backhaul posé sur un nouveau site doit sortir correctement à l'export suivant
sans qu'on touche au code. L'ordre de parcours est figé (nord → sud) pour que
deux exports des mêmes données rendent exactement la même image.

##### Détails qui ont une raison

- **Une ville par page**, pas les trois sur une : réduites au tiers d'une page,
  les étiquettes deviennent illisibles — or c'est pour les lire qu'on imprime.
- **Calque dessiné à 2× puis réduit en LANCZOS** : PIL ne lisse pas les formes,
  et des pastilles crénelées sur un fond de carte net se voient immédiatement.
- **Rendu dans un thread** côté endpoint : ~1 s de composition CPU, à ne pas
  laisser sur la boucle asyncio (les polls passent par le même process).
- **`fonts-dejavu-core` dans l'image backend**. Sans police vectorielle, le
  service **refuse de rendre** (503) au lieu de sortir une carte aux noms
  illisibles — l'image est le produit.
- **Attribution dessinée DANS l'image**, pas à côté : elle doit survivre à un
  copier-coller de la carte hors du document. Son texte vient de `bounds.json`,
  donc du script qui a téléchargé les tuiles — changer de fournisseur d'imagerie
  sans changer la mention devient impossible.
- **Planches en JPEG et pas en PNG** : la planche finie est une PHOTO, que le
  sans-perte fait peser dix fois plus (9,9 Mo contre 1,6 Mo sur Nouakchott, pour
  un document Word qui dépassait alors 13 Mo).

##### Vue CARTE de la topologie (Google Maps) — 2026-08-10

Bascule **Graphe / Carte** dans l'en-tête de `/topology` (`TopologyView`). Le
**graphe reste la vue par défaut** : il est complet (tous les sites y figurent,
même sans position connue) et ne dépend d'aucun service externe.

Ce que la carte apporte et que le graphe ne peut pas : la **distance** et la
**direction**. Un backhaul de 400 m et un de 12 km sont deux traits identiques
sur un graphe en couches.

⚠️ **Aucune donnée nouvelle n'est demandée au terrain** : la carte est peinte
depuis la **même réponse** `/network-topology` que le graphe — coordonnées
comprises, jointes côté service depuis **`site_locations`** (les 17 pylônes,
semés depuis UISP en médiane par site, cf. `models/site_location.py`). Les deux
vues ne peuvent donc pas se contredire, et basculer ne coûte pas une requête.

⚠️ **Le barème de couleurs est PARTAGÉ, pas recopié** : `lib/topologyColors.ts`
(`edgeColor`, `downSiteSet`, `siteColor`) est importé par `TopologyGraph` **et**
par `TopologyMap`. Une liaison a la même couleur dans les deux vues ; deux
écrans du même réseau qui se contrediraient sur l'état d'une dorsale seraient
pires que pas de carte. Même raison pour `lib/googleMaps.ts` : le verrou
anti-double-injection du script doit être au niveau **module et commun aux deux
pages** qui affichent une carte (`/map` et `/topology`), sinon chacune injecte
son `<script>` et Google refuse le second (« included multiple times »).

⚠️ **Un site sans position n'est PAS escamoté** : il est nommé sous la carte
(« N sites sans position connue »), et ses liaisons ne sont pas tracées — une
carte qui omet un site sans le dire se lit comme un réseau qui n'a pas ce site.
Même principe que les `outliers` de la carte des clients. La jointure se fait
sur la chaîne **exacte** (`site_locations.site` = `devices.site`) : ne jamais
« nettoyer » les noms, le double espace de « A2  ARF1 » est voulu et le
normaliser ferait disparaître ce site.

Détails de rendu : liaisons **sous** les marqueurs, radio en **tirets** (via
`icons` répétés — une polyline Google n'a pas de `dash`), filaire en trait
plein, redondance en trait plus épais ; marqueur de site **vert / ambre / rouge**
(`siteColor` : ambre = une partie en panne, rouge = site entièrement tombé — les
confondre enverrait chercher une panne de site pour un seul secteur HS) ;
`labelOrigin` décale le nom **sous** la pastille (sans lui, Google centre
l'étiquette sur le point et le nom recouvre la couleur d'état) ; cadrage
automatique **une seule fois** (le rejouer annulerait le zoom de l'opérateur).
La sélection de site est **partagée** avec le graphe : basculer garde le filtre.

#### Profils d'accès — qui voit quoi (2026-09-18)

Jusqu'ici tout compte capable de se connecter avait le **contrôle total** : une
seule population d'utilisateurs, aucune notion de droits, `require_user_or_api_key`
sur tous les routers. Un opérateur de support pouvait couper un abonné, supprimer
un équipement et réécrire l'inventaire.

Trois briques, dans l'ordre où l'administrateur les emploie :

1. **Le catalogue** (`core/permissions.py`) — tout ce que le système sait faire,
   groupé comme la barre latérale. Source unique de vérité, même rôle que
   `alert_constants.py` pour les `alert_type`.
2. **Un profil** (`models/profile.py`) — un nom et les clés cochées dans ce
   catalogue. Créé depuis `/admin`.
3. **Un compte** (`users.profile_id`) — identifiant, mot de passe, **un seul**
   profil. « Untel est Agent » se lit d'un coup d'œil, ce qu'un cumul de profils
   rendrait impossible ; un cas particulier se traite en créant un profil de plus.

##### PAGE, DATA et ACTION sont trois natures distinctes

C'est ce qui porte tout l'intérêt du système : un agent voit la page FAI **sans**
pouvoir couper un abonné. Les fondre en une seule case rendrait ce cas
impossible — or c'est exactement celui qui a motivé le travail. `PermissionKind`
sépare les trois, et le formulaire de `/admin` les rend en trois blocs
(« Interfaces visibles » / « Informations visibles » / « Actions autorisées »).

**`DATA` répond à une question que `PAGE` ne sait pas poser** : « il a le droit
d'ouvrir cet écran, mais a-t-il le droit d'en voir TOUS les chiffres ? ». Premier
cas : `fai.stats`, les compteurs en haut de `/access` (total, actifs, bloqués, et
les badges des onglets) — un profil de supervision doit pouvoir traiter la ligne
d'un abonné sans lire la **taille commerciale du parc**.

⚠️ **Un droit `DATA` s'applique CÔTÉ SERVEUR, obligatoirement.** C'est toute sa
difficulté : contrairement à une page ou à une action, qu'on refuse, la donnée
voyage dans la **même réponse** que le reste de l'écran. La masquer dans le
navigateur la laisserait parfaitement lisible dans l'onglet réseau — le droit ne
vaudrait rien tout en donnant l'impression du contraire, c.-à-d. le pire des deux
mondes. `deps.caller_has_permission(request, clé)` sert à retirer le bloc de la
réponse ; `test_data_permissions_are_enforced_server_side` échoue si une clé
`DATA` n'est appliquée dans aucun endpoint.

⚠️ **On retire, on ne met pas à zéro.** `stats` passe à **`null`**, jamais à un
objet de compteurs à 0 : « 0 client » est un chiffre **faux**, pire que pas de
chiffre (et il déclencherait la bannière « parc vide » sur un réseau d'un millier
d'abonnés). L'absence se distingue, un zéro non — même règle que les trous de
`lr_metric_samples` et que les liaisons « non mesurées » de `/topology`.

⚠️ **Une clé d'API reçoit toujours la réponse ENTIÈRE** (`caller_has_permission`
rend vrai sur le drapeau `auth_via_api_key`) : une clé est une identité de
machine, sans profil. La traiter comme « aucun droit » amputerait silencieusement
les réponses servies à l'outillage d'exploitation, sans la moindre erreur pour le
dire.

⚠️ **Le droit porte sur les CHIFFRES, pas sur la navigation** : sans `fai.stats`,
les onglets de filtre restent en place et perdent seulement leur badge. Filtrer,
chercher et trier continuent de fonctionner — c'est la taille du parc qui est
retirée, pas la capacité à traiter un abonné.

##### ⚠️ AUCUN masquage de façade — la règle est sans exception

Tout droit de nature `DATA` est appliqué **côté serveur** : la donnée est retirée
de la réponse, pas seulement de l'écran. Les cinq qui existent le sont —
`fai.stats`, `sites.client_counts`, `dashboard.stats`, `capacity.totals`,
`clients.count`.

⚠️ **Un drapeau `ui_only` a existé le 2026-09-18 et a été RETIRÉ le jour même**, à
la demande de l'opérateur : il permettait de marquer une permission comme
« masquage d'affichage seulement », et `dashboard.stats` l'a porté quelques
heures. Décision : ce qui disparaît de l'écran doit disparaître de la réponse.

**Ne pas le réintroduire.** Sa seule fonction serait d'offrir un chemin FACILE
vers une protection de façade — et le défaut qu'il produit est le plus coûteux de
la famille : on croit cloisonné ce qui ne l'est pas, donc on cesse de chercher.
Avec la règle sans exception, le chemin sûr est le seul chemin, et
`test_data_permissions_are_enforced_server_side` échoue tant qu'une clé `DATA`
n'est appliquée nulle part.

##### Où vit la décision d'affichage

Le composant teste l'**absence de la donnée** (`stats === null`,
`clients_online === null`, `summary.total === null`), **jamais** un `can()`.
Corollaire : **un droit `DATA` n'a pas de clé dans `lib/permissions.ts`.**

⚠️ Redire un droit déjà appliqué côté serveur avec un `can()` le mettrait à deux
endroits qui finiraient par diverger — et c'est la version frontend qui serait la
fausse : elle peut se tromper dans les deux sens, alors que la donnée est ou
n'est pas là.

⚠️ **`None`, jamais 0, et la forme de la réponse est conservée** : les clés
restent présentes (un consommateur qui lit `summary["total"]` ne lève pas
d'erreur) mais aucune valeur n'est inventée. « 0 équipement » sur un parc de 1300,
« 0 client en ligne » sur un site qui en porte 128 — ce sont des chiffres FAUX,
qui se lisent comme un effondrement du réseau. L'absence se distingue, un zéro
non.

##### `sites.client_counts` — pourquoi celui-là est appliqué côté serveur

« Clients en ligne » et « Clients bloqués » des cartes de `/sites`. Il mérite une note à
lui pour une raison précise : **sommés sur les sites, ces deux compteurs
reconstituent exactement ce que `fai.stats` retire de `/access`** (total d'abonnés, part bloquée). Les laisser partir au
navigateur ouvrirait une porte dérobée sur le chiffre qu'on vient de fermer à
côté, et `fai.stats` ne vaudrait plus rien.

⚠️ **« Équipements infra » et « Pannes » restent visibles** : c'est ce qu'un
profil de supervision vient chercher sur cette page, et ce ne sont pas des
chiffres commerciaux. Masquer les quatre laisserait une carte quasi vide.

⚠️ Mis à **`None`**, jamais à 0 — « 0 client en ligne » sur un site qui en porte
128 se lirait comme une **panne totale du site**.

##### `capacity.totals` — retirer les chiffres SANS vider la page

Les deux cercles LTU/airMAX de `/capacity` disparaissent. La section **« Capacité
par site » RESTE AFFICHÉE** : elle garde ses **pourcentages** et perd le
« 39/120 » — on voit quel site est plein, pas combien d'abonnés il porte.
Restent aussi : **« Rockets saturés »** et « Capacité infra par site ».

⚠️ **On ne peut PAS simplement retirer `sites` de la réponse.** « Rockets
saturés » n'est pas une section servie par le backend : le **navigateur** la
construit en parcourant `sites[].rockets[]`. Un retrait en bloc ferait donc
disparaître la seule section que l'opérateur veut garder — l'inverse exact de la
demande. Le retrait est chirurgical (`_strip_totals`) : `families` → `None`, les
agrégats `ltu`/`airmax` de chaque site → `None`, et `rockets[]` **réduit aux
saturés**.

⚠️ **Réduire `rockets[]` n'est pas cosmétique** : garder tous les Rockets
laisserait le compte de clients de CHACUN dans la réponse, et un `reduce` dans
la console redonnerait le total que les cercles annonçaient.

⚠️ **Tous les sites restent** (même sans Rocket saturé) : la section infra s'en
sert pour savoir vers lesquels on peut naviguer.

⚠️ **Le pourcentage est calculé par le SERVEUR** (`_ratio_only` → `load_pct`).
Envoyer `consumed` et `capacity` pour que le navigateur fasse la division
reviendrait à envoyer les deux chiffres qu'on retire : c'est le **quotient** qui
part, jamais ses opérandes. Il n'est pas écrêté à 100 % — un site à 125 % doit
se voir.

⚠️ **Les pistes des barres passent en pleine largeur** quand les chiffres sont
retirés. Leur longueur est normalement proportionnelle à la capacité absolue
(échelle commune `globalMax`) : la garder redonnerait **à l'œil** le rapport de
taille entre sites, c.-à-d. le chiffre qu'on vient d'enlever, sous forme de
dessin.

⚠️ **Les barres cessent d'être cliquables** : le détail d'un site n'est QUE des
comptes par Rocket (connectés/max), donc le clic mènerait soit à un tableau vide,
soit à l'information même qu'on retire. La navigation reste ouverte depuis
« Rockets saturés », qui mène à ses propres lignes.

⚠️ **`unknown` est CONSERVÉ** : c'est un compte de **Rockets** à capacité
indéterminée — du matériel, pas des abonnés.

⚠️ **Deux autres écrans consomment `/network-capacity`** et ont dû suivre — c'est
le typage nullable qui les a révélés, pas une relecture :
- **`/reports`** affiche les mêmes cercles. Sa section 1 **entière disparaît**,
  en-tête comprise, et la section suivante se **renumérote** : un document qu'on
  imprime et fait circuler ne peut pas s'ouvrir sur « 2. », ça se lirait comme
  une page manquante.
- **La fiche d'un Rocket** (`DeviceDetailModal`) perd son bloc de capacité —
  « 12 / 20 clients » est exactement le chiffre retiré. Un Rocket **saturé** y
  reste renseigné, comme sur la page.

##### `clients.count` — le compteur qui n'existe pas dans la réponse

Le **« N clients »** du bandeau de `/clients`, et la colonne « Clients » des
tableaux par site et par Rocket.

⚠️ **Les deux vont ensemble, ce n'est pas un choix** : le compteur du bandeau
n'est **pas** envoyé par le serveur — le navigateur l'**additionne** depuis le
`client_count` de chaque site. Il n'existe donc aucune version qui garde les
colonnes en masquant le total : leur somme **est** le total, et la laisser serait
un masquage de façade.

⚠️ **Les volumes consommés restent entiers** : le droit porte sur le NOMBRE
d'abonnés (la taille commerciale du parc), pas sur leur trafic.

⚠️ La colonne est **retirée**, pas vidée : une colonne « Clients » dont toutes
les cellules sont blanches se lit comme une panne de collecte, pas comme un droit
manquant.

##### ⚠️ Le contrôle est sur les ROUTES, pas sur l'écran

Masquer un bouton ne protège rien : le proxy du dashboard relaie les appels avec
le **cookie de session** de l'utilisateur, donc un compte « agent » peut appeler
n'importe quelle route à la main depuis l'onglet réseau de son navigateur. Une
permission qui n'est pas posée sur la route **n'existe pas**. Le frontend
(`lib/permissions.ts`, `AppShell`) sert seulement à ne pas proposer des écrans
qui répondraient 403.

⚠️ Le contrôle **ne peut pas** vivre dans `middleware.ts` : celui-ci tourne à
l'edge, ne parle pas à la base, et ne connaît que la **présence** du cookie —
jamais les droits qu'il porte. C'est déjà la raison pour laquelle il ne vérifie
pas la validité de la session.

**`tests/test_access_control.py::test_every_route_is_gated`** refuse toute route
sans permission qui ne figure pas explicitement dans `_UNGATED_BY_DESIGN` (avec
sa raison à côté). Sans ce test, une route ajoutée plus tard serait ouverte à
tout compte connecté pendant que l'écran donnerait l'impression d'un
cloisonnement en place — rien n'échoue, rien n'est journalisé, personne ne
cherche.

##### ⚠️ Les cinq clés tierces PASSENT OUTRE — et c'est indispensable

Une clé d'API est une identité de **machine**, sans profil. La clé maîtresse
ouvre déjà l'API entière par définition, et les cinq clés cloisonnées
(`/fai`, `/fai/verify`, `/uisp/assign`, `/content-filter`, `/client-signal`) sont
déjà limitées à leur route par leur propre dépendance de router. Leur imposer un
profil n'ajouterait aucun cloisonnement — et **casserait le système de paiement**.

Le mécanisme : chaque dépendance cloisonnée pose `request.state.auth_via_api_key`
(`deps._mark_api_key_auth`), que `require_permission` consulte **avant** de
chercher un profil. Sans ce drapeau, la dépendance de permission
re-authentifierait par `require_user_or_api_key` — qui ne connaît que la clé
maîtresse — et `POST /fai/block` répondrait **401 au système de paiement** :
aucun impayé ne serait plus coupé, sans que rien d'autre n'échoue.
Verrouillé par `test_scoped_third_party_keys_bypass_profiles`.

⚠️ La dépendance produite par `require_permission` s'appelle **`permission_guard`**,
et ce nom est public : les tests de cloisonnement (`test_uisp_assign_scoped_key`,
`test_client_signal_scoped_key`, `test_content_filter_api`) énumèrent les
dépendances d'une route pour vérifier qu'elle ne porte **que** son auth
cloisonnée, et écartent celle-ci **par son nom**. Un filtre large (« ignorer ce
qu'on ne connaît pas ») laisserait au contraire passer exactement ce que ces
tests interdisent.

##### Le profil Administrateur détient tout PAR CONSTRUCTION

`is_system=True`, colonne `permissions` **vide**, et
`profile_service.effective_permissions` teste `is_system` **avant** de lire la
colonne. Y figer la liste des clés du jour rendrait l'administrateur aveugle à
toute permission ajoutée plus tard — et la première oubliée pourrait être celle
qui ouvre l'administration elle-même.

Il est **verrouillé** : ni renommable, ni supprimable, ni éditable. Décocher une
case sur le profil de l'unique administrateur est le geste d'apparence la plus
anodine du formulaire, et celui dont la conséquence est la plus lourde.

##### Quatre refus, tous dans le SERVICE

`profile_service` (jamais dans les endpoints — un second chemin d'écriture les
contournerait sans qu'aucun test d'API ne le voie) :

- le profil système ne se modifie ni ne se supprime ;
- le **dernier administrateur actif** ne peut être ni supprimé, ni désactivé, ni
  rétrogradé (`assert_last_admin_survives` — « actif » compte, sinon on pourrait
  désactiver le dernier admin utilisable tant qu'il en reste un désactivé) ;
- un profil **encore porté** par des comptes ne se supprime pas (la FK est en
  `ON DELETE RESTRICT`, mais le service refuse avant, avec le nombre de comptes) ;
- un administrateur ne peut pas se retirer **à lui-même** l'administration
  (`assert_not_self_locking`) : le geste reste possible, il faut qu'un AUTRE le
  fasse — ce qui est aussi la trace de qui l'a décidé.

Un superviseur dont plus personne ne peut administrer les comptes se répare à la
main en base, sur le serveur de production. Ces quatre refus sont le seul
obstacle entre un clic et cette situation.

##### ⚠️ Un compte SANS profil n'a AUCUN droit, jamais tous

Le sens sûr : un compte créé de travers, ou orphelin d'un profil effacé à la
main, ne doit pas se retrouver administrateur. La migration `e1f2a3b4c5d6`
rattache donc **tous les comptes existants** au profil Administrateur — c'est la
lecture fidèle de l'existant (jusque-là ils avaient tout), et sans elle ils se
retrouveraient devant un dashboard vide **sans recours par l'interface**, la
section qui affecte un profil exigeant elle-même `admin.users`.
`scripts/create_admin.py` pose le même profil et **refuse de créer un compte**
si la migration n'a pas tourné.

##### Détails qui ont une raison

- **`profiles.permissions` est une colonne JSON, pas une table d'association** :
  la liste des clés possibles est définie par le CODE, donc une jointure
  n'apporterait ni intégrité réelle (il faudrait la resynchroniser à chaque
  déploiement) ni requête utile, et coûterait une écriture multi-lignes là où un
  profil s'enregistre en un `UPDATE`. Même raisonnement que
  `devices.policy_overrides`.
- **Une clé de permission ne se renomme pas à la légère** : elle est persistée.
  La renommer retire le droit à tous les profils qui la portaient, sans le
  moindre message — il faut une migration qui réécrive les lignes.
- **La session est résolue UNE FOIS par requête** (`deps._resolve_session_user`,
  mémoïsé sur `request.state`). Les routers portent déjà `require_user_or_api_key`
  et les permissions s'ajoutent **par route** (une dépendance de router étant
  additive et non surchargeable) : sans mémoïsation, chaque appel du dashboard
  paierait deux fois la lecture de session. `User.profile` est en `lazy="joined"`
  pour la même raison — il est relu à chaque requête authentifiée.
- **Changer le profil d'un compte révoque ses sessions** : les droits sont relus
  à chaque requête, donc le changement s'appliquerait sans reconnexion — mais
  l'interface déjà affichée a été construite sur les anciens droits et
  continuerait de proposer des boutons qui répondent désormais 403.
- **Désactiver un compte révoque ses sessions** : sans ça il resterait dans la
  place jusqu'à l'expiration du cookie (12 h), et le geste ne voudrait rien dire.
- **Le nom d'utilisateur n'est pas modifiable** après création : c'est la clé qui
  relie le compte à ses traces (journaux, agent d'une action FAI). Le changer
  réécrirait le passé à moitié.
- **`admin.access` / `admin.profiles` / `admin.users` sont trois droits** :
  le premier seul donne une vue en LECTURE de qui a le droit de quoi, sans
  permettre d'y toucher.
- **Le frontend ne recopie pas le catalogue** : `/admin` construit son formulaire
  depuis `GET /access-control/permissions`. Ajouter une permission au backend la
  rend cochable sans toucher au dashboard. Les seules chaînes écrites côté
  frontend sont celles des points de décision d'affichage, groupées dans
  `lib/permissions.ts` (`PERM`) — et deux tests vérifient que les deux listes ne
  divergent pas, une faute de frappe y masquant un écran **en silence**, pour
  tout le monde, administrateur compris.

#### Barre de recherche globale (bandeau de l'application) — 2026-08-10

`AppShell` porte un **bandeau collant** (`sticky top-0`) présent sur toutes les
pages du dashboard, avec la recherche d'équipement/client (`DeviceSearchBar`,
raccourci **Ctrl/⌘+K**, navigation ↑ ↓ Entrée). Source : `/devices/search`
(nom ou IP — le nom d'un LR porte le nom **et le téléphone** du client).

Le composant est **le même** que celui de `/sites`, généralisé par props
(`placeholder`, `className`, `shortcut`) plutôt que dupliqué ; le champ local de
`/sites` a été retiré (doublon à 60 px du bandeau). Le raccourci est sous prop
parce que **deux champs le réclamant se voleraient le focus** — il est réservé à
l'instance globale.

Choisir un résultat navigue vers **`/sites?device=<id>`**, le deep-link qui
existait déjà (« Voir l'équipement → » de `/lr-health`) : la barre n'invente
aucun chemin d'ouverture qui lui soit propre.

⚠️ **Le paramètre `?device=` est CONSOMMÉ** (retiré de l'URL) une fois la fiche
ouverte, sinon rechercher **deux fois** le même équipement ne rouvrirait pas sa
fiche (URL inchangée ⇒ aucun changement de dépendance ⇒ aucun effet).

⚠️ **Aucun garde « déjà traité » sur ce deep-link.** Il y en avait un
(`lastHandledDevice`) : combiné au drapeau `cancelled`, il verrouillait la fiche
sur un **chargement perpétuel** en **Strict Mode** (activé par défaut en dev sur
l'App Router, donc invisible en build de prod) — la 1re passe posait le garde et
lançait le fetch, son nettoyage l'annulait, la 2e ressortait sur le garde, et
plus personne ne posait la fiche alors que la requête répondait 200.

Le bandeau porte aussi le **bouton de retour du menu** quand celui-ci est replié
(`/topology`) : il flottait auparavant en `absolute` par-dessus le contenu, avec
un `pl-16` pour dégager la place — deux bricolages supprimés.

#### Enrôlement UISP d'un CPE (pose de la clé par SSH) — 2026-07-28

Un CPE ne remonte dans l'inventaire UISP que s'il porte la **clé du contrôleur**
dans ses clés `unms.*` (config airOS). Un abonné actif qui ne l'a pas est
invisible — donc potentiellement **non facturé** : c'est la liste « découverts
par radio mais absents de UISP » de `/access-diagnostics`. `ssh_service.set_uisp_key`
la pose **sans reboot ni coupure** (écriture config → `cfgmtd -w -p /etc/` →
`killall -SIGHUP udapi-bridge`, le signal que le firmware s'envoie lui-même).
Validé sur **airOS 8.7.11** (NanoStation 5AC) et **airOS 6.3.24** (LiteBeam M5).

Trois règles qu'aucune doc Ubiquiti ne donne, toutes découvertes en échouant :

1. **`/tmp/system.cfg` et `/tmp/running.cfg` doivent être IDENTIQUES** au moment
   de la pose. Modifier `system.cfg` seul : le CPE se connecte au contrôleur puis
   refuse de persister, **en boucle 1×/s**, avec `unms_key_store_airos: … is
   different from … not saving new UNMS key`. On écrit donc UN fichier canonique
   aux deux emplacements. ⚠️ Le symptôme ressemble à « mauvaise clé » alors que
   le journal dit `connection established`.
2. **La clé qu'on écrit n'est qu'un jeton d'enrôlement.** Après adoption, le
   contrôleur émet une clé **propre à l'équipement**, le démon réécrit `unms.uri`
   et la persiste en flash tout seul (le suffixe change au passage :
   `+allowSelfSignedCertificate` posé → `+allowUntrustedCertificate` en place).
3. **`/var/run/unms-conn-status` est un drapeau de SESSION, pas un état
   d'enrôlement** : le démon se déconnecte après 30 s d'inactivité et met ~1 min
   à rétablir après un redémarrage, donc il vaut **0 par intermittence sur un
   équipement parfaitement enrôlé**. Le SIGHUP ne fait d'ailleurs pas toujours
   relire la config (une clé erronée est restée en flash pendant que la session
   établie rapportait encore `1`).

**Conséquence de conception — l'idempotence porte sur l'HÔTE de `unms.uri`**
(`ssh_service.uisp_uri_host`), jamais sur le jeton (que le contrôleur réécrit)
ni sur le drapeau de session (qui clignote). Le contrôleur réécrit le jeton mais
ne déplace jamais l'équipement vers un autre hôte. Se fier au drapeau écrasait la
clé propre d'un équipement sain dès qu'un clic tombait sur un 0 transitoire —
reproduit sur un M5 le 2026-07-28, clé à restaurer à la main.
`force=True` passe outre : **uniquement** pour une **clé orpheline** (équipement
supprimé de UISP — il se connecte sans jamais être adopté ; signature :
`connection established` toutes les ~32 s, jamais de `got unmsSetup`,
`unms-conn-time` VIDE). Sur un équipement sain, forcer le **dé-enrôle**.

**⚠️ La clé d'enrôlement cesse d'être honorée — vérifier sa fraîcheur AVANT une
campagne.** Chronologie du 2026-07-28 : la même clé a adopté trois CPE à 09:25,
09:39 et 09:58, puis a été **refusée à 10:23 et 10:35**. Le second échec est
décisif : il portait sur un CPE **absent de UISP** dont la config venait d'être
rendue correcte (deux fichiers identiques, 4 clés, flashé) — le CPE se connecte,
ne reçoit jamais `unmsSetup`. Ni l'état de l'équipement ni le fait qu'il soit
déjà connu du contrôleur n'expliquent donc l'échec : c'est la **clé** qui n'est
plus valable. Indice corroborant dans le journal : `Using deprecated option
allowSelfSignedCertificate, please replace it with allowUntrustedCertificate` —
les équipements réellement adoptés portent tous la forme récente.

**En pratique : régénérer la clé dans UISP → Paramètres → Équipements juste avant
une campagne d'enrôlement**, et ne pas compter sur une valeur posée il y a des
semaines. Une clé morte fait échouer *toute* la campagne, proprement (rien n'est
cassé) mais intégralement.

⚠️ **Corollaire sur `force`** : forcer avec une clé morte sur un équipement
adopté lui fait PERDRE sa clé propre et le sort de UISP (constaté sur un 5AC
adopté à 09:25, forcé à 10:23). Il a fallu réécrire sa clé propre, **récupérée
dans la sauvegarde**, pour qu'il revienne (adoption en 6 s). C'est LA raison de
toujours sauvegarder la config avant d'écrire.

**Jeu de clés par famille** : airOS 8 → 4 (`status`, `ui_url`,
`unms_redirector`, `uri`) ; airOS 6 → 2 (`status`, `uri`), et 2 suffisent. On
écrit à chaque famille exactement la séquence validée sur elle. ⚠️ Un CPE non
enrôlé n'a que les 2 clés **vides** : il faut en **ajouter**, pas substituer.

Exposition : `POST /devices/{id}/enroll-uisp` (unitaire) +
`POST /access-diagnostics/enroll-uisp` (lot, avec `force`), bouton par ligne et
« Tout enrôler » sur la page **Diagnostics d'accès**. `lrs.uisp_enrolled_at`
enregistre le dernier enrôlement réussi — il sépare « jamais tenté » de « adopté,
en attente du sync quotidien », mais n'atteste PAS la présence dans UISP (seul
`uisp_synced_at`, écrit par le sync, le fait). Aucun job d'enforcement : un
enrôlement est ponctuel, le réappliquer périodiquement dé-enrôlerait.

#### Un équipement d'infra redevenu abonné (2026-08-12)

Une **LiteBeam P2P déposée d'un mât et réinstallée chez un client** change de
NATURE sans changer d'identité (même MAC, même ligne `devices`). Aucun des trois
chemins ne reprenait ce changement, et **chacun refusait pour une bonne raison** :

1. **Sync infra** — `classify_device` rend `None` pour un `sta-ptmp` : la ligne
   n'est même plus regardée (elle tombe dans le `continue` des ~1000 abonnés), et
   la reclassification était **à sens unique** (`_convert_to_ptp_litebeam` sait
   faire `rocket`/`lr` → `ptp_litebeam`, jamais l'inverse).
2. **Sync des stations** — la MAC est bien au roster, mais `match.device_type != "lr"`
   → `skipped["type_conflict"]`, jamais importée. La passe de suppression ne la
   voit pas non plus (elle ne cible que `isinstance(d, Lr)`).
3. **Découverte radio** — l'AP la rapporte à chaque poll, mais
   `discovery_service._mac_held_by_non_lr` refuse de créer un LR sur une MAC
   d'infra (sans ce garde c'était une `UniqueViolationError` qui empoisonnait la
   session — les 5 violations + 9 cascades du 2026-08-11).

**Personne ne possédait la rétrogradation** : le sync auditait « ce que UISP
appelle infra », jamais l'inverse. Cas fondateur, `1C:6A:1B:B6:36:F8` : figée
7 jours sur « A2 TJN1 » avec une IP morte pendant que UISP la donnait **active**
chez un client sous A2-TS1-OMNI.

Le coût n'est pas cosmétique : la ligne fantôme est comptée dans la capacité
infra du site (`INFRA_COUNTED_TYPES`), pingée par `infra_ping_job` — donc
`device_unreachable` **ouvert et notifié sur WhatsApp pour un équipement sain** —
et elle rougit le compteur « n/1 » du site sur `/topology` ; pendant ce temps
l'abonné n'existe **nulle part** : absent de `/access`, de la consommation, et
**incoupable** par le système de paiement (`POST /fai/block` répond 404, faute de
ligne `lr`).

`_demote_reclassified_stations` tourne **en tête** de `sync_uisp_devices` (donc
avant `sync_uisp_stations`, même transaction : sinon la ligne ressortirait en
`type_conflict`). Elle convertit la sous-classe en place
(`_convert_ptp_litebeam_to_lr`) et **s'arrête là** : l'AP, le site, le nom CRM et
l'IP sont posés juste après par `sync_uisp_stations` avec ses règles habituelles
(`_adopt_uisp_attribution` — `last_discovered_at` est NULL sur cette ligne, donc
UISP gagne l'arbitrage). Rien n'est deviné de ce qu'un écrivain existant sait
déjà faire. Les incidents ouverts sont traités comme ceux d'un LR qui tombe :
disponibilité conservée en `resolved` (le journal des coupures les a comptés),
le reste purgé.

⚠️ **Trois garde-fous, verrouillés par `tests/test_uisp_demote_ptp_to_station.py`** :

- **Jamais sur une absence** — seule une affirmation POSITIVE du contrôleur dans
  le payload courant rétrograde (`role=station` **ET** `wirelessMode=sta-ptmp`).
  Un mode absent, ou un `sta-ptp`, n'affirme rien : `sta-ptp` **est** l'extrémité
  d'un lien P2P, c'est précisément ce qu'un `ptp_litebeam` doit rester.
- **`ptp_litebeam` UNIQUEMENT — surtout pas un AF60.** Un AF60 annonce
  `role=station` à un bout de **chaque** lien P2P : c'est son état NORMAL (c'est
  pour ça que `classify_device` teste son modèle AVANT le rôle). Le rétrograder
  arracherait un backhaul de l'infra à chaque sync. Rockets, switches et UISP
  Power ne sont pas concernés non plus. La garantie est **structurelle** (seul ce
  `device_type` est candidat), pas un filtre sur le payload.
- **Visible** — journalisée en INFO, comptée dans le résumé du sync (`demoted`,
  échantillon `samples.demote`) et prévisualisable en `?dry_run=true`.

⚠️ **Convertir, jamais supprimer/recréer** : l'identité (`devices.id`, MAC) est
préservée, donc les métriques, l'historique des courbes et le journal FAI de
l'abonné restent accrochés à la même ligne.

#### Association client CRM (2026-07-28)

`POST /uisp/assign` transpose le geste manuel de l'opérateur : chercher la MAC
dans UISP, la voir en « unknown », cliquer dessus et choisir le client. Le
contrat est **volontairement minimal — une MAC et un id CRM, rien d'autre**.

⚠️ **Le « site » ne fait PAS partie du contrat.** UISP ne rattache pas un
équipement à un client mais à un **site**, et c'est le site qui porte
`ucrm.client.{id,name}`. Traduire l'id CRM en site est de la plomberie interne :
le mot n'apparaît ni en entrée ni en sortie de l'API. La table de correspondance
vient de `GET /nms/api/v2.1/sites` — **aucune clé CRM n'est nécessaire** (l'API
CRM `/crm/api/v1.0/` refuse d'ailleurs le token NMS en 401, elle a ses propres
App Keys).

**Pourquoi l'id CRM et pas le nom** (mesuré sur 1410 sites clients) : 1402 ids
distincts contre 1395 noms — **7 noms désignent deux clients différents** (« Ba,
Amadou » = clients 1361 et 1369). Le nom seul assignerait au mauvais abonné.

**Clients à plusieurs services** : **6 sur 1402** en ont (donc plusieurs sites).
L'id du client ne suffit alors pas → l'appelant précise `crm_service_id`. Sans
lui : **409 avec la liste des services**, jamais d'arbitrage — choisir au hasard
rattacherait l'abonné au mauvais service, en silence et durablement.

⚠️ **Le service se désigne par son ID, jamais par son nom** : les services d'un
même client portent régulièrement des noms **identiques** (client 11 → trois
« 20Mb TEST » ; client 1005 → trois « AirFiber 15Mb Familial »). L'id est unique
sur tout le contrôleur (1410 ids pour 1410 sites, **zéro doublon**), donc il
détermine le site à lui seul. Il est quand même vérifié comme appartenant au
client annoncé : un appelant qui intervertit deux ids rattacherait sinon
l'équipement à un tout autre abonné sans que rien ne le signale.

⚠️ **Un équipement déjà rattaché à un AUTRE client n'est jamais déplacé en
silence** : refus 409 `device_already_assigned` avec l'id **et le nom CRM** du
détenteur actuel, `force: true` pour passer outre (`reassign`, l'ancien nom, reste
accepté). Déplacer un CPE est légitime (matériel récupéré et réinstallé ailleurs)
mais **retire son rattachement à l'abonné actuel** — une MAC saisie de travers
ferait ce dégât sans que rien ne le signale. Même principe que le contrôle
d'identité avant blocage : aucune action ne doit pouvoir toucher le mauvais
abonné par accident. Un équipement déjà chez le **bon** client est un no-op
(aucune écriture), donc l'appel est rejouable sans effet.

⚠️ **Le nom d'hôte de l'équipement n'est utilisé nulle part** — ni comme critère,
ni en sortie (messages et journaux ne citent que MAC et ids CRM). Un CPE s'annonce
sous un nom qu'il s'est donné (« <contrat>-<nom du client> ») ; s'en servir
revient à identifier par un nom, et les noms se ressemblent (« Keida, Mariem
Oumar » vs « Sall, Mariem oumar » = deux clients CRM distincts).

**Ordre imposé** : vérifier le client CRM **avant** de toucher à l'équipement
(inutile de poser une clé pour un client qui n'existe pas, et un échec ne laisse
alors aucune trace) ; puis, si l'équipement est absent du contrôleur, lui poser
la clé (sans elle il ne se déclare jamais → rien à associer) ; puis attendre qu'il
se déclare (60 s au plus, dans le budget global de l'appel) et l'associer dans le
même appel. `pending_registration` + `retry_after_seconds` seulement s'il ne s'est
pas déclaré à temps.

#### Filtre de contenu par plateforme — l'API tierce (2026-08-19)

`endpoints/content_filter.py` + `client_block_service.set_platform_block`. Un
système tiers nous envoie une **MAC** et un **nom de plateforme** (`tiktok`) et
demande de la bloquer ou de la rétablir. Tout le mécanisme est celui de la page
`/content-block` : SSH sur le LR, empoisonnement DNS dnsmasq, intention
persistée, ré-appliquée toutes les 120 s. **Aucune logique de filtrage n'est
réécrite** — la route traduit une intention puis appelle `set_content_block`.

⚠️ **L'ensemble stocké ne veut PAS dire « bloqué » — son sens dépend de la
DIRECTION.** `Lr.blocked_categories` liste ce qui est coupé en `denylist`, et
ce qui est **le seul joignable** en `allowlist`. Un `append` naïf sur un client
en allowlist ferait donc de TikTok le seul site accessible à l'abonné à qui on
demandait de le **bloquer** — silencieusement et durablement. D'où
`platform_target_categories`, qui traduit l'**intention** (joignable / pas
joignable) au lieu d'éditer l'ensemble brut : bloquer **ajoute** en denylist et
**retire** en allowlist. La réponse expose les deux (`blocked_platforms` =
l'effectif, `categories` = le brut) parce que le brut est ininterprétable sans
`mode`.

⚠️ **Un seul cas est REFUSÉ (409)** : bloquer la dernière plateforme encore
autorisée d'un client en allowlist. L'ensemble deviendrait vide, or un ensemble
vide **efface le filtre** (contrat de `set_content_block`) — c.-à-d. rouvrirait
**tout l'internet** à cet abonné, l'inverse exact de l'ordre reçu. On refuse
plutôt que de surprendre.

⚠️ **Sans filtre actif, la direction stockée est un vestige** et est ignorée :
`content_block_mode` garde la dernière direction employée même après un
effacement, et l'honorer obligerait, pour bloquer TikTok, à énumérer tout
l'internet comme « autorisé ». On repart alors en `denylist`.

⚠️ **CUMULATIF, contrairement à `PUT /devices/{id}/content-block`** qui prend
l'ensemble complet (juste pour la page, où l'opérateur voit toutes les cases).
Un tiers qui n'envoie qu'une plateforme n'a pas à connaître — ni à réémettre —
l'état complet du client, qu'un opérateur a pu changer entre-temps.

⚠️ **Il n'y a plus de catégorie `google`** (retirée le 2026-08-25, décision
opérateur) : couper `google.com` emportait `gstatic`/`googleapis`/
`googleusercontent`, donc reCAPTCHA, les cartes intégrées et les polices — une
part énorme du web pour l'abonné, très au-delà de ce que l'opérateur croyait
cocher. **`youtube` reste** et ne l'a jamais incluse (les deux ne se séparent
que par le DNS, ils partagent AS15169). Migration `b1c2d3e4f5a6` = **ménage de
données seul** : sans elle la clé dormirait dans `blocked_categories` alors que
`_normalize_categories` la jette à chaque lecture — même comportement, mais la
colonne mentirait. ⚠️ **Le retrait n'est PAS symétrique** : en `denylist` il
**rend** Google accessible (l'intention), en `allowlist` il le **coupe** (la clé
y listait le joignable) et, si c'était la seule entrée, l'ensemble devient vide
donc **le filtre entier s'efface** — la migration nomme ces lignes dans le
journal, elle ne peut pas deviner la politique à leur place.

⚠️ **`adult` (contenu 18+) est une PSEUDO-plateforme** (2026-08-24) : même verbe
pour l'appelant, tout autre mécanisme derrière. Il n'a **pas** de liste de
domaines — « tous les sites adultes » se compte en millions, intenable sur une
radio — donc il bascule le résolveur amont du dnsmasq du LR vers un résolveur
familial (cf. `content_block_family_resolvers`), et son état vit dans la colonne
booléenne **`lrs.block_adult_content`**, jamais dans `blocked_categories`.

**Ne JAMAIS l'ajouter à `CONTENT_BLOCK_LABELS`** pour « simplifier » : ce dict
pilote `content_block_catalog()`, qui ferait un `getattr` sur un
`content_block_domains_adult` inexistant — et s'il existait vide, l'API rendrait
`200 « filtre appliqué »` en n'ayant **rien** bloqué, exactement la panne que la
stricte `validate_platforms` existe pour rendre impossible. D'où deux tuples
séparés : `VALID_CONTENT_CATEGORIES` (les domaines, ce que voient
`_normalize_categories` et `content_block_domains_for`) et
`VALID_CONTENT_PLATFORMS` (= + `adult`, ce que voit l'API tierce seule). La
séparation est **structurelle**, pas un filtre.

Quatre conséquences, chacune vérifiée par `tests/test_content_filter_api.py` :

- ⚠️ **Le court-circuit sans-SSH de `set_platform_block`** (`blocked_categories
  is None and not target` → « rien à retirer ») attrapait de plein fouet une
  demande de blocage 18+ sur un client vierge : aucune catégorie cible, donc
  `ok=True` annoncé **sans qu'aucune session SSH ne s'ouvre**. Il teste
  désormais aussi le booléen et le sens de la demande.
- **Une demande 18+ SEULE ne repasse pas par `platform_target_categories`** :
  sur un client sans catégorie active, celle-ci rend « denylist » — donc
  renverserait au passage la direction d'un client en `allowlist` que personne
  n'a demandé de changer. Catégories et direction restent alors intactes
  (`mode=None`).
- **Le 409 « dernière plateforme autorisée » ne le concerne pas** : un booléen
  ne vide aucun ensemble, il ne peut pas rouvrir tout l'internet à l'abonné.
- **`effective_blocked_platforms` prend le booléen en 3e argument** — sans quoi
  `GET /status` répondrait « aucune plateforme bloquée » juste après un
  `POST /block` réussi.

⚠️ **En mode `allowlist`, poser le 18+ n'ajoute rien** : le catch-all
`address=/#/0.0.0.0` abat déjà tout ce qui n'est pas explicitement autorisé, et
les domaines autorisés partent vers `content_block_allow_resolver` par une
directive **par domaine** qui court-circuite le résolveur familial. L'intention
est quand même enregistrée (elle redevient effective si le client repasse en
`denylist`) et rapportée dans `blocked_platforms`.

⚠️ **Une plateforme inconnue est refusée (400)**, là où `_normalize_categories`
les ignore silencieusement. Ce silence est juste pour un **rejeu** d'un ensemble
déjà stocké, et faux pour une API : un `titkok` mal orthographié rendrait `200`
en n'ayant rien bloqué, et le défaut se découvrirait sur un abonné toujours sur
TikTok. `validate_platforms` est donc délibérément plus stricte que le chemin
interne.

⚠️ **Rien n'est écrit dans le journal FAI** : celui-ci recense les **coupures
d'accès**, et y mêler du filtrage de contenu changerait le sens de ses lignes —
et le format d'un fichier **déjà écrit** (cf. **Agent d'une action FAI**). Le
`user` transmis est journalisé dans le log applicatif à côté de l'action.

Doc d'intégration : `docs/api-content-filter.md`. Verrouillé par
`tests/test_content_filter_api.py`.

#### Agent d'une action FAI — le champ `user` (2026-08-06)

Le système de paiement transmet désormais **qui** déclenche chaque coupure :
`user` dans le corps de `POST /fai/block` et `/fai/unblock` — e-mail de l'agent
pour un geste manuel, ou libellé automatique (`auto system` pour la campagne
d'impayés, `auto retry` pour le rejeu). Écrit dans la piste d'audit
(`fai_audit`), rendu **en seconde ligne de la colonne « Origine »** de
`/fai-journal` (pas de colonne à lui : le tableau en porte déjà 7) et **inclus
dans la recherche** de la page (« toutes les coupures ordonnées par untel » est la
question qu'on pose à un journal d'audit).

⚠️ **`user` n'est pas `source`.** `source` est déduit du **motif** et dit quel
SCRIPT a appelé (`Block_all.php`, `enforce`, `script`…) ; `user` dit qui est
derrière — deux agents passent par le même script. Les deux colonnes coexistent.

⚠️ **Facultatif, et ça n'est pas une facilité** : un ordre de coupure ne doit
jamais échouer sur un champ d'audit manquant (un abonné impayé resterait en ligne
pour ça). Aucun contrôle sur la valeur non plus — ce n'est pas un compte chez
nous ; elle est seulement normalisée (espaces réduits, 120 caractères max, `|`
neutralisé) puis journalisée telle quelle.

⚠️ **Le format du journal a changé sur un fichier DÉJÀ écrit** — c'est le vrai
risque de ce changement, et il porte sur la RELECTURE : `fai_audit._parse`
reconnaît le champ à sa **forme** (`_USER_FIELD_RE`), pas à sa position, parce
que le nombre de champs ne sépare pas les deux formats (un ancien message
contenant un ` | ` produit lui aussi 9 morceaux). Repasser à un split à arité
fixe rejetterait d'un coup **tout l'historique antérieur** — c.-à-d. effacerait
la piste d'audit en la laissant sur disque. Verrouillé par
`tests/test_fai_audit_user.py`.

⚠️ **Portée : la ligne de la DEMANDE, pas ses suites.** L'agent est journalisé
sur l'action que l'API a reçue. Les lignes émises **plus tard** par le job
d'enforcement pour le même ordre (`RETRY_OK`, `ABANDON`, `IDENT_KO`,
`ROUTER_BLOCK`) restent sans agent : rien ne le porte en base. L'attribuer aussi
aux rejeux demanderait une colonne sur `lrs` (donc une migration) — non fait,
délibérément.

#### Demandes de coupure — la demande ET l'état réel (2026-09-16)

Page `/fai-requests` : ce que le système de paiement a **demandé**, croisé avec
l'état **du jour** de chaque client. Répond à la question que ni le journal ni la
base ne savaient traiter seuls — « la campagne du 12 a-t-elle vraiment coupé tout
le monde ? ».

⚠️ **Deux fraîcheurs dans la même ligne, et c'est tout l'intérêt** : les champs
du journal sont **figés à l'instant de l'action**, la clé **`current`** est
**relue en base à chaque affichage**. Lire `ok` comme statut courant ferait
afficher « non appliqué » sur un client parfaitement coupé — une demande ratée à
11 h 02 est régulièrement rattrapée à 11 h 04 par `RETRY_OK`, ou couverte par
`ROUTER_BLOCK`. C'est leur **DÉSACCORD** qui porte l'information, dans les deux
sens : « échec » + « coupé par le routeur » = rien à faire ; « appliquée » +
« NON COUPÉ » = le client a redémarré son LR et la coupure est tombée.

⚠️ **Le verdict « sur le LR ou sur le routeur » a UNE seule implémentation** —
`client_block_service.enforcement_state`, extraite de `endpoints/fai.py` où elle
était inline. `/fai/block`, `/fai/status` et cette page rendent donc le même
verdict pour le même client. Son cas piégeux : un LR **abandonné** porte un
`client_block_enforced_at` **antérieur à l'abandon** (qu'un reboot a pu effacer),
donc `unenforceable_reason` **disqualifie** l'équipement et la coupure est
attribuée au routeur — exactement le raisonnement de `desired_router_block`, qui
laisse le routeur couvrir ces clients-là.

⚠️ **`known=false` n'est PAS « pas coupé »** : le sync UISP **supprime** les
stations déprovisionnées alors que le journal, append-only, leur survit. Une MAC
hors inventaire est donc un cas **normal**, rendu « Fiche supprimée » — on ne
sait rien de ce client, et le dire est la seule réponse honnête.

⚠️ **L'attribution à `Block_all.php` repose sur une CHAÎNE** (le préfixe de
`reason`, cf. `_REASON_SOURCES`). Si le script change sa formulation, ses
demandes retombent en `payment` — donc un écran vide ne prouve rien, et la page
propose « Voir toutes les origines » précisément là où l'opérateur conclurait à
tort que rien n'a été demandé. Corollaire non corrigé : `POST /fai/unblock` ne
calcule **aucune** origine, les déblocages du script sont indistinguables.

⚠️ **`stats` reste le compte de TOUT le fichier**, jamais de la sélection (son
contrat d'origine) : les tuiles de cette page comptent donc sur `entries`.

Filtres : origine, plage de jours (`start`/`end` UTC, **fin incluse**, 422 si
dépareillées — la convention de `/clients/consumption`, pas une seconde à
retenir), recherche, et l'état courant côté client. Le barème de rendu est dans
**`lib/faiActions.ts`**, partagé avec `/fai-journal` : deux copies des libellés
finiraient par se contredire (même raison que `lib/topologyColors`). Verrouillé
par `tests/test_fai_requests_view.py`.

#### DÉBIT vs CAPACITÉ — deux mesures distinctes (2026-07-20)

Piège corrigé le 2026-07-20 : le « débit » de la fiche équipement était lu dans
`capacity.*`, c.-à-d. la **capacité**. « Débit DL » et « Capacité DL »
sortaient de la même source et affichaient la même valeur, alors que le
dashboard Ubiquiti montre bien deux séries (**140 Mb/s** de capacité pour
**94 kb/s** de trafic réel sur le même lien).

| Notion | Clés | Sens |
|---|---|---|
| **Capacité** | `dl_capacity_mbps` / `ul_capacity_mbps` | Ce que le lien **pourrait** écouler (UI « RX CAPACITY ») |
| **Débit** | `dl_throughput_mbps` / `ul_throughput_mbps` | Ce qui **circule réellement** (UI « RX THROUGHPUT ») |
| **Modulation** | `dl_phy_rate_mbps` / `ul_phy_rate_mbps` | Taux PHY négocié — **ni** l'un **ni** l'autre. airMAX-M (wstalist) et SNMP seulement |

Source du débit par famille — **jamais la même clé, et jamais dérivable de la capacité** :
- **LTU** : `peer.common.counters.txRate/rxRate` — ⚠️ l'unité est le **bit/s**, pas le kb/s (vérifié sur un lien réel afltu v2.4.1 : `rxRate 191961 ÷ 8 ÷ rxPPS 16 = 1500 o/paquet`, soit la MTU exacte ; lu en kb/s ça donnerait 192 Mb/s sur un lien à 51,8 Mb/s de capacité). Les compteurs reflètent l'interface **locale** (égaux au bit près à `interfaces[].statistics`) : on poll le **Rocket**, donc `tx` = AP→CPE = **DL du client**. ⚠️ Les clés `txkbps/rxkbps` **n'existent pas** — les chercher laissait le débit vide sur tout le parc LTU
- **airMAX AC** : **`wireless.throughput.rx/tx`**, bloc **hors de `sta[0]`** — c'est pour ça qu'il avait échappé au parser. ⚠️ **Direction inversée** : on interroge le CPE, donc son `rx` est le **descendant** client et son `tx` le **montant**
- **AF60** : **`interfaces[wlan0].statistics.rxRate/txRate`** (bit/s), **surtout PAS `peers[0].common.counters`** — VÉRIFIÉ sur un AF60-LR réel le 2026-08-03 (10.135.80.1, fw v2.6.8, 6 relevés à 10 s). Le bloc `peers` est **relayé par la radio et retarde** : il a annoncé **0,06 Mb/s pendant que le lien écoulait 76,69 Mb/s** — une courbe bâtie dessus montre des effondrements qui n'ont pas eu lieu. `wlan0` colle au bit près à `eth0` à chaque relevé (ce qui entre par la radio ressort par le cuivre). Unité prouvée par la taille de paquet : `66_100_104 ÷ 8 ÷ rxPPS 6520 = 1267 o` < MTU. ⚠️ **SENS** : `rx`/`tx` sont relatifs à l'équipement interrogé → rattachés au `dl`/`ul` que le firmware emploie lui-même dans `linkQuality.capacity` (déjà la source de `dl/ul_capacity_mbps`), donc **`dl` = ce que l'AF60 REÇOIT**. Preuve interne à la capture : `capacity.dl=600000 < ul=975000` avec `mcs.rxIdx=6 < txIdx=9` (et `linkScore` dl 26 < ul 43) — la direction la moins bien modulée est la moins capable. `wlan0` absent ⇒ clés `None` (trou), **jamais** de repli sur le bloc `peers`. Fixture entière + test de non-régression : `tests/test_af60_api_service.py`. ⚠️ Aucune règle d'alerte AF60 ne lit le débit : casser source ou sens ne ferait échouer **rien d'autre** que ces tests
- **LiteBeam M5** : **aucun débit instantané nulle part** — ni `wstalist`, ni `status.cgi`, ni `ifstats.cgi` (vérifié sur un M5 réel, fw v6.3.24 XW). Le débit est **DÉRIVÉ du delta des compteurs d'octets** par `jobs._derive_throughput_from_counters`, exactement comme le fait l'écran « Monitor > Throughput » du M5 lui-même. ⚠️ C'est une **moyenne sur l'intervalle de poll** (3-8 min sur la sonde SSH), pas l'instantané des autres familles. Le sens est **fourni par l'appelant** (`throughput_from_counters=("radio_rx_bytes", "radio_tx_bytes")`), jamais deviné : sur une **station** ce que la radio reçoit est le DESCENDANT client, sur un AP ce serait l'inverse. Pas de relevé précédent ou compteur remis à zéro (reboot) → clé **absente** (trou), jamais un 0. Le taux PHY reste dans `dl/ul_phy_rate_mbps`
- **Capacité du M5** : le « **TX/RX Rate** » de son écran Status (= le taux PHY négocié, `wstalist` `rx`/`tx`) est mappé sur `dl/ul_capacity_mbps`. C'est le **seul** chiffre de capacité que le M5 donne : `airmax.capacity` y vaut 0 et `polling.capacity` est un **pourcentage**. ⚠️ Optimiste — le débit utile airMAX tourne autour de la **moitié** du taux PHY. ⚠️ **SENS** : on interroge la STATION, donc son `tx` = MONTANT et son `rx` = DESCENDANT (l'inverse était câblé, hérité de la convention LTU où l'on poll l'AP ; vérifié en comparant `sta.cgi` et `status.cgi` au même instant)
- **SNMP (airMAX AP)** : aucun débit — seulement le taux PHY dans `dl/ul_phy_rate_mbps`. La dérivation par compteurs n'y est **pas** branchée : le sens y est inversé (AP) et personne ne l'a vérifié

**Capacité idéale supprimée** (`tx_ideal_mbps`/`rx_ideal_mbps`) : on affiche la
capacité réelle. Les règles `capacity_low`/`capacity_ul_low`, qui reposaient sur
le ratio réel/idéal, sont supprimées avec elle (migration `z9k0l1m2n3o4`, qui
renomme aussi l'historique des courbes sans perte).

**`throughput_anomaly` a été SUPPRIMÉE** (2026-07-20). Elle ne surveillait pas
ce que son nom indiquait : sur un Rocket elle lisait `tx_rate_mbps`, qui ne
venait que du SNMP airMAX et valait le **taux de modulation PHY** — ni un débit
ni une capacité — et sur les Rockets LTU la clé était absente, donc la règle ne
s'exécutait jamais. Supprimés avec elle : l'alert_type, la politique, les
libellés, les 3 réglages (`throughput_anomaly_drop_pct` / `_min_mbps` /
`_failure_threshold`), l'injection EMA `_inject_throughput_baseline` et les
baselines `_throughput_ema` en base (migration `z9k0l1m2n3o4`).

Le **débit agrégé de l'AP** (somme du trafic de ses CPE, calculée dans
`ltu_api_poll_job`) est conservé : il ne sert plus à aucune règle, seulement à
**afficher** le débit sur la fiche d'un Rocket comme sur celle d'un LR.

⚠️ **La fixture de test airOS était trimmée** « aux seuls champs que le parser
lit », ce qui avait fait conclure à tort que le firmware n'exposait pas le
débit. Une fixture doit rester la preuve de ce que l'équipement envoie, pas le
miroir de ce que le code sait déjà lire.

#### Occupation d'un backhaul AF60 — « c'est plein » (2026-08-12)

Troisième grandeur, à ne confondre ni avec le débit ni avec la capacité :
`link_occupancy_pct`, le **temps d'antenne consommé**. C'est elle qui répond à
« ce backhaul est-il saturé ? », question à laquelle ni le débit ni la capacité
ne répondent seuls — la saturation est leur **rapport**.

##### Le firmware ne l'expose pas — vérifié, ne pas re-chercher

Relevé sur `10.135.80.1` : `/api/v1.0/statistics` ne contient **ni airtime, ni
duty cycle TDD, ni utilisation**. `wireless.radios[0]` = `{id, linkState,
frequency, channelWidth, waveAi, serviceUptime, dfs}` et `linkQuality` =
`{signal, snr, capacity, linkScore, idealSignal, mcs}` ; les seuls `usage` du
payload sont ceux du **CPU et de la RAM** du boîtier. La dérivation n'est pas un
raccourci, c'est le seul chemin.

##### La formule — somme des deux sens

```
occupation = dl_débit/dl_capacité + ul_débit/ul_capacité        (saturé à 100 %)
```

Le lien est **TDD** (une porteuse 60 GHz de 2160 MHz, `channelWidth.tx`) : les
deux sens se **partagent** le temps d'antenne, chacun consommant la fraction
qu'il lui faut. D'où la somme.

⚠️ **Surtout PAS `débit_total / total_capacity_mbps`**, le réflexe naturel :
cette clé est la **moyenne** des deux sens (l'agrégat à un partage 50/50, ce que
le dashboard affiche en « TOTAL CAPACITY »). Avec dl_cap 1801 / ul_cap 1201 et
1800 Mb/s en descendant, elle rend **120 %** — une occupation au-dessus de 100 %
prouve la formule fausse ; la somme des temps d'antenne rend 99,9 %. Les deux
formules restent proches sur un lien peu chargé (11,36 % contre 8,82 % sur la
fixture) : **rien ne signalerait la substitution** hors
`tests/test_af60_link_occupancy.py`.

##### Pourquoi le quotient est exact et pas seulement plausible

`capacity.dl/ul` a **déjà le rendement MAC appliqué** — donc c'est du *goodput*,
la même grandeur que les compteurs de `wlan0`, et le rapport est une vraie
fraction de temps. Rapporté à la table MCS 802.11ad, le **même facteur 0,78**
sort des trois modulations observées :

| MCS | débit PHY 802.11ad | capacité annoncée |
|---|---|---|
| 6 (QPSK 1/2) | 1540 Mb/s | 1201 |
| 8 (QPSK 3/4) | 2310 Mb/s | 1801 |
| 9 (QPSK 13/16) | 2502,5 Mb/s | 1951 |

Et `capacity.dlIdeal = 1951950` garde la décimale : `2502,5 × 0,78 = 1951,95`,
exact. (Contrôle indépendant de la table : `1801/1201 = 1,4996` contre
`2310/1540 = 1,5000`.)

##### Le total sature, les DEUX PARTS disent par quel bout

Les deux termes de la somme sont conservés (`link_occupancy_dl_pct` /
`link_occupancy_ul_pct`, dont la somme **est** `link_occupancy_pct`) parce que le
total seul n'est pas actionnable : un lien à 94 % dont **89 dans un seul sens**
n'appelle pas le même geste qu'un lien rempli symétriquement à 47/47. Le message
d'alerte les nomme (« descendant 89 % / montant 5 % »), l'infobulle de la liaison
les affiche, et chacune a sa courbe d'historique.

- ⚠️ **Seul le TOTAL porte un seuil.** Tracer la ligne des 90 % sur une part
  isolée ferait croire qu'un descendant à 89 % est au bord de la rupture, alors
  que le lien peut déjà être à 91 % au total (donc en alerte) ou à 89 %
  seulement (donc pas encore). C'est la somme qui sature, le lien étant TDD.
- ⚠️ **Sur une LIAISON, les sens sont nommés PAR LES SITES**
  (`occupancy_a_to_b_pct` / `occupancy_b_to_a_pct` via `edge_occupancy`), jamais
  en descendant/montant : `dl` d'un bout est le `ul` de l'autre
  (`A→B = ul de A = dl de B`), exactement la convention de `edge_traffic`.
  L'inverser afficherait la charge à l'envers sur la moitié des liaisons sans
  que rien n'échoue. Le graphe les retraduit en ↓/↑ **uniquement** sur une arête
  d'arbre, où l'amont est connu.
- Un **seul bout qui répond suffit** à donner les deux sens : chaque équipement
  voit l'une en réception et l'autre en émission.
- ⚠️ Le total n'est **pas** recalculé depuis les deux parts : il vaut le plus
  haut des totaux **par équipement**, chacun étant un instantané cohérent de ses
  quatre valeurs. Quand les deux bouts s'accordent — le cas normal — la somme
  des parts retombe dessus.

##### Deux causes, une seule alerte — et c'est voulu

L'occupation monte si le **trafic augmente** *ou* si la **capacité s'effondre**
(modulation dégradée par la pluie en 60 GHz). Dans les deux cas le lien ne passe
plus ce qu'on lui demande. C'est la seule mesure qui attrape les deux ensemble,
et c'est ce qui la rend utile après un **report de trafic sur un chemin de
secours** : le lien de secours est debout, de pleine capacité, `traffic=active`
donc **vert** — et pourtant à bout de souffle.

##### Précautions

- ⚠️ **Un relevé isolé ne prouve rien.** Les deux opérandes sont bruités : sur
  70 s de mesure le débit a varié **×1,7** (89,93 → 153,42 Mb/s) et la capacité a
  sauté d'un cran de MCS. C'est l'anti-flap
  (`AF60_OCCUPANCY_FAILURE_THRESHOLD`, 4e cycle) qui tranche.
- ⚠️ **Moyenner les RATIOS, pas les opérandes** :
  `moyenne(débit)/moyenne(capacité) ≠ moyenne(débit/capacité)`. Moyenner d'abord
  effacerait le pic d'une capacité effondrée à trafic constant — précisément
  l'événement cherché. Gratuit ici : la clé arrive déjà divisée dans
  `persist_device_metrics`, donc le bucket de `lr_metric_samples` moyenne le bon
  nombre.
- ⚠️ **Jamais écrêtée à 100 %** : un dépassement signale une capacité périmée par
  rapport au trafic (la capacité saute par crans, le débit est continu) —
  information de diagnostic, et le lien est saturé dans les deux cas.
- ⚠️ **Sur une liaison, MAX des deux bouts** (`edge_health`), alors que la
  capacité prend le `min` : dans les deux cas on retient l'extrémité la plus mal
  en point, mais ici « plus mal » veut dire **plus haut**. On prend l'occupation
  **déjà calculée par chaque équipement** — croiser le débit de A avec la
  capacité de B apparierait une valeur fraîche à une valeur périmée.
- **Non mesurée ⇒ `null`, jamais 0** (les liaisons fibre n'en ont pas : deux
  switches aux bouts). Une occupation absente n'est pas une liaison au repos.

##### Où ça se voit

Courbe **« Occupation du lien »** sur la fiche de l'AF60 (`GRAPH_METRICS` →
`MetricHistoryModal`, avec la ligne du seuil critique), ligne **Occupation** dans
l'infobulle d'une liaison sur `/topology` (rouge si saturée), et l'incident
`af60_link_saturated` sur `/incidents`. Seuils réglables depuis la page
**Seuils** (catégorie `p2p_link`).

##### Le SITE saturé sur `/topology`

`site_occupancy_map` fait le passage de la liaison au site : chaque site porte
`occupancy_pct` (sa liaison **la plus chargée**) et `saturated`. Rendu par un
**anneau violet** autour de l'icône du site, dans les **deux** vues (graphe et
carte — barème dans `lib/topologyColors`, `SATURATION_COLOR`), plus le
pourcentage à côté du compteur « 14/1 ».

⚠️ **Même mesure que le goulot d'une route** (cf. **Routes vers Internet**), vue
sous deux angles : ici « ce site a une liaison pleine », là « sur CE chemin,
voici le maillon qui cédera ». Aucun des deux n'invente de seuil — les deux
lisent `occupancy_pct` et le verdict `saturated` du backend.

- ⚠️ **Canal visuel SÉPARÉ, jamais une nuance de la couleur du site.** La
  saturation est **orthogonale** à la disponibilité : un site dont tous les
  équipements répondent peut être saturé, et c'est même LE cas cherché (un
  backhaul de secours qui encaisse toute une branche est debout, de pleine
  capacité, et écoule — donc **vert partout**). Fondre les deux ferait que
  chaque état masque l'autre. L'anneau ceint l'**icône**, dont la position est
  fixe : il ne peut pas chevaucher un nom de site long, contrairement à un
  badge posé au bord de la carte.
- ⚠️ **Attribuée aux DEUX extrémités** d'une liaison pleine (les deux bouts sont
  gênés). Ne marquer que l'aval supposerait que le trafic emprunte l'arête
  d'**arbre**, or `parent` vient d'un parcours en largeur du **câblage** et non
  du routage : après un basculement, le chemin qui porte le trafic est
  justement celui que l'arbre ne montre pas. On n'affirme que le mesuré, et le
  survol du trait dit **quelle** liaison.
- ⚠️ **Le MAX, jamais la moyenne** : un site à 5 liaisons dont une saturée est
  un site à problème ; moyenner le noierait sous les quatre saines.
- Un site dont aucune liaison n'est mesurée (fibre) reste **absent** du calcul →
  `occupancy_pct: null`, pas d'anneau, **jamais 0 %** (qui se lirait « fluide »).

⚠️ **Pas de notification WhatsApp** — le type est délibérément hors de
`WHATSAPP_ALERT_TYPES` (décision opérateur du 2026-08-12, à la mise en service) :
ses seuils n'ont **aucun historique terrain**, et c'est le seul type dont la
cause peut être une simple hausse de trafic plutôt qu'une panne. On observe
d'abord ce que le parc produit, on cale les seuils, puis on décide. L'y ajouter
est **une ligne** dans `alert_constants`, sans rien changer d'autre — le
verrouillage étant dans `tests/test_af60_link_occupancy.py` pour que ce soit un
choix conscient et non un effet de bord.

#### Le M5 sert bien `status.cgi` — mais en schéma airOS 6

Vérifié le 2026-07-21 sur un LiteBeam M5 (fw v6.3.24 XW) : il **répond** à `status.cgi`, contrairement à ce qu'on croyait. Mais sa structure est celle d'airOS 6 — champs **à plat** sous `wireless` (`signal`, `ccq`, `txrate`, `rxrate`, `polling.capacity`) et **aucun bloc `sta[]`**. Le parser airOS AC, qui lit `wireless.sta[0]`, n'en tire donc **que l'uptime**. La conclusion pratique (passer par le SSH `wstalist`) reste la bonne ; c'est la raison qui était fausse. ⚠️ `wireless.polling.capacity` y est un **pourcentage** (« airMAX Capacity 33 % »), pas des Mb/s — ne pas le mapper sur `dl_capacity_mbps`.

#### Politique device_metrics (history vs latest) — `persist_device_metrics` dans `jobs.py`
Tous les jobs de polling persistent leurs métriques via `persist_device_metrics(session, device_id, metrics, unit_map)`. Règle unique : si le `metric_name` est dans `HISTORY_METRICS`, on **empile** une ligne par cycle (série temporelle conservée) ; sinon on **écrase en place** (1 ligne par `(device_id, metric_name)` via DELETE+INSERT). `HISTORY_METRICS` = les **seules** métriques relues comme série par un consommateur, c.-à-d. **uniquement les compteurs bytes** :
- `peer_tx_bytes`, `peer_rx_bytes`, `radio_rx_bytes`, `radio_tx_bytes` → deltas `LAG()` de `consumption_service` (24h/7j/30j).

Tout le reste est collapsé (latest-only) **dans `device_metrics`** — y compris `lr_latency_ms`, `total_capacity_mbps`, `dl_capacity_mbps`, `ul_capacity_mbps`, `dl_throughput_mbps`, `ul_throughput_mbps` et les autres métriques radio (`signal_dbm`, `cinr_db`, `ccq_pct`, `link_potential_pct`, `local/remote_rx_rate_idx`).

⚠️ **Les courbes de la fiche équipement ne contredisent PAS cette politique** : leur série vit dans la table dédiée **`lr_metric_samples`** (buckets 5 min, cf. `lr_metric_history_service`), écrite par le même `persist_device_metrics` pour les seules clés de `GRAPH_METRICS`. C'est exactement pour ne pas rouvrir le robinet du bloat dans `device_metrics`. Donc : **vouloir une nouvelle courbe ne justifie JAMAIS d'ajouter une métrique à `HISTORY_METRICS`** — il faut l'ajouter à `GRAPH_METRICS`. La page « Liaisons clients » tourne en LIVE (`get_live_link_health`, fetch direct LTU/airOS), pas sur `device_metrics`. La matview `lr_health_metric_stats_30d` + son job de refresh ont été supprimés (migration `x5d6e7f8a9b0`). L'alert engine lit ses baselines (EMA throughput, deltas d'erreurs) depuis `AlertState`, **jamais** depuis `device_metrics` → collapser ne casse aucune alerte. Sans cette politique, un seul UISP Power empilait ~25 métriques toutes les 30 s (~70k lignes/jour) que rien ne relit.

#### Résumé quotidien de consommation (2026-09-24)

`client_consumption_daily` + `client_consumption_daily_rollup_job` +
`scripts/backfill_consumption_daily.py`.

**Le problème qu'il résout.** La consommation ne se LIT pas, elle se CALCULE :
somme des deltas positifs entre relevés successifs des 4 compteurs d'octets de
`device_metrics`. Répondre à « combien ce client a-t-il consommé en mars »
obligeait donc à conserver **tous** les relevés de mars — c'est la raison pour
laquelle cette table n'avait **aucune rétention** et grossissait sans fin
(58,4 M lignes / 5,9 Go au 2026-09-24 ; 22 Go avec ses index avant le REINDEX).

**Le principe.** Une journée écoulée ne change plus. On fait la soustraction
**une fois**, la nuit suivante, et on garde le total : 1 ligne par
(device, compteur, jour) au lieu de 1440 relevés × 4 compteurs.

⚠️ **Même forme de ligne que les matviews** (`device_id`, `metric_name`,
`bytes`, `samples`, `first_sample_at`) : c'est ce qui permet de servir une
plage de dates depuis le résumé **sans réécrire** le calcul ni le regroupement
site → Rocket → client. Ne pas « simplifier » en stockant descendant/montant :
la correspondance compteur → sens dépend de la famille radio et vit dans
`consumption_service`, en un seul endroit.

⚠️ **La clause `CASE` du rollup doit rester IDENTIQUE** à celle de la requête
live (delta négatif = compteur remis à zéro → 0 ; delta aberrant → 0). Une
divergence ferait qu'une journée archivée ne correspond plus à ce que la
journée en cours affiche pour le même client — un écart invisible.

⚠️ **Lookback de 6 h avant minuit** (`_ROLLUP_LOOKBACK`) : sans lui, le premier
relevé de la journée n'a pas de prédécesseur, `LAG` rend NULL, et l'octet
consommé entre le dernier relevé de la veille et le premier du jour serait
perdu — chaque jour, pour chaque client.

**Ce que ça change aux lectures** (`consumption_service`) :

| Vue | Avant | Après |
|---|---|---|
| 24 h | SQL live | **inchangé** |
| **7 j / 30 j** | matviews `client_consumption_30d` / `_7d` | **résumé + les deux bords en live** (2026-09-25) — même fenêtre, mêmes chiffres |
| **Plage de dates** | live sur des mois de relevés | **somme du résumé** (déjà alignée sur minuit : aucun bord) |
| **Depuis toujours** | live sur tout l'historique | **résumé + journée en cours** |

Une plage de dates porte sur des **journées entières UTC** : elle s'aligne
exactement sur le résumé. `_aggregate_via_daily` recoud les deux moitiés — les
journées déjà totalisées, et la partie encore brute (aujourd'hui, ou un jour
que le job de nuit n'a pas traité). ⚠️ **Résumé vide ⇒ tout repasse en live** :
le comportement d'avant, jamais un total amputé.

##### Les deux matviews ont été SUPPRIMÉES (2026-09-25)

`client_consumption_30d` et `client_consumption_7d`, avec leurs deux REFRESH
nocturnes (migration `i5d6e7f8a9b0`). Deux raisons indépendantes :

1. **Elles interdisaient la rétention.** Chaque REFRESH relit la fenêtre
   entière de `device_metrics` — 30 jours pour l'une. Purger au-delà de 7 jours
   aurait fait afficher à `/clients` une consommation de 30 jours **calculée
   sur 7** : un chiffre faux, sans la moindre erreur pour le dire.
2. **Leur REFRESH coûtait > 19 min d'E/S** — c'est l'incident du 2026-07-20
   (sonde LR à ~40 min/tour, `ltu_api_poll` à 0/60 Rockets).

⚠️ **Les chiffres affichés ne bougent PAS** : les trois fenêtres restent
**glissantes à la seconde**, exactement comme avec les matviews.
`_aggregate_via_daily` découpe en **trois** — `[lower → minuit)` en live, les
**journées entières** depuis le résumé, `[minuit → maintenant)` en live :

```
        bord de tête            milieu                bord de queue
   [ lower ─── minuit )   [ journées entières ]   [ minuit ─── now )
         live                   résumé                   live
```

⚠️ **Le bord de TÊTE n'est pas un raffinement, c'est la fenêtre elle-même.**
Une version intermédiaire (quelques heures le 2026-09-25) alignait les fenêtres
sur les journées, faute de ce bord : « 7 j » consulté le matin rendait jusqu'à
**14 % de moins** qu'avant — une baisse de trafic qui n'a jamais eu lieu.
Prendre la journée entière de `lower` à la place ferait l'erreur inverse
(jusqu'à 24 h de trop).

⚠️ **Aucun double comptage à la jonction** : le résumé d'une journée inclut
déjà l'octet consommé de part et d'autre de minuit (son lookback de 6 h), et la
requête de tête s'arrête à minuit **exclu**.

⚠️ **C'est ce bord de tête qui BORNE la rétention** : le bord le plus ancien de
« 30 jours » se calcule sur des relevés de **30 jours**. D'où une rétention de
**33 j** (30 + 3 de marge) et non de 7. Le plancher est **dérivé**
(`consumption_service.deepest_raw_window_days()`), jamais écrit en dur : le jour
où un onglet « 90 jours » est ajouté, la purge refuse d'elle-même de descendre
sous 91 jours au lieu de servir un total amputé en silence.

##### La rétention, enfin (2026-09-25)

`device_metrics_retention_job` (défaut **33 j**), une fois le résumé rempli et
**vérifié** (68 To contre 68 To sur les mêmes journées, écart **+0,107 %** —
positif et attendu, le résumé rattrapant l'octet consommé de part et d'autre de
minuit).

⚠️ **33 jours et pas 7** : le gain disque n'est pas le seul critère. Les
fenêtres de `/clients` étant glissantes, descendre sous 31 jours viderait le
bord de tête de « 30 jours » et amputerait le total **sans aucune erreur**. La
vraie prise de ce travail, c'est la suppression des deux REFRESH de 19 min et
la **borne** posée sur une table qui grossissait sans fin (5,9 Go → ~1,6 Go),
pas le dernier gigaoctet.

Ce qui se perd au-delà de la rétention est le détail **infra-journalier**
(« combien entre 14 h et 15 h le 3 mars »), jamais le total d'une journée ni
d'une période. Les trois garde-fous sont décrits dans la ligne
`DEVICE_METRICS_RETENTION_*` du tableau des variables d'environnement.

### Device types reconnus
| `device_type` | Polling |
|---|---|
| `ltu_rocket` | Ping + SNMP (ath0/eth0) + API HTTP (signal, CCQ, CINR, CPE peers, distance) |
| `ltu_lr` | Ping + SNMP + Sonde transit SSH (ping internet depuis le device) |
| `uisp_switch` | Ping + SNMP standard (ports, vitesse, erreurs) |
| `uisp_power` | Ping + API REST (voltage, current, power, batterie) |

### Page /incidents = INFRASTRUCTURE uniquement (suppression côté client, 2026-06-09)
La page `/incidents` ne montre que les incidents **d'infrastructure**. Les incidents **côté client** ne sont **ni créés ni stockés** (purge DB via migration `z7f8a9b0c1d2`). Le découpage est **par device** (`rule_category`), **pas par alert_type** : les types radio (`signal_low`, `ccq_low`, `cinr_low`, `radio_link_degraded`, `high_rx_tx_errors`) se déclenchent à la fois sur les **Rockets de base station** (infra → gardés) et sur les **LR abonnés** (client → supprimés), donc filtrer sur la string `alert_type` masquerait de vraies alertes infra. Le garde-fou unique est `incident_service.is_suppressed_incident(device, alert_type)`, appelé en tête de `open_incident` (retourne `(None, False)` sans rien créer) — tous les appelants ne déréférencent l'incident que sous `if is_new`, donc un `None` est sûr. **`airmax_down` est infra** (Rocket airMAX = AP de base, pas le LiteBeam abonné). Exceptions explicites (cf. `alert_constants`) :
- `CLIENT_KEPT_ALERT_TYPES = {}` — **vide** (plus aucune exception « gardé même sur un LR »).
- `INFRA_DEVICE_SUPPRESSED_ALERT_TYPES = {lr_bridge_mode_misconfig}` — supprimés **toujours**, même sur un device infra : **`lr_bridge_mode_misconfig` (LR en bridge) par la page `/access`** (politique 2026-06-25 — purge DB via migration `l9a0b1c2d3e4`) : ces deux-là sont surfacés sur leur page dédiée, jamais comme incident.

Conséquence : plus aucune notification ni ligne `alerts` pour les alertes client (signal/ccq/cinr/capacity sur LR, `lr_link_substandard`, `lr_no_transit`, `lr_latency_high`, `lr_discovered`/`lr_ip_changed`/`lr_reassigned`). Les jobs continuent de sonder les LR (latence/transit/SSH) et d'incrémenter leurs `AlertState` ; seul l'incident final est court-circuité.

### Bandeau d'anomalies à acquitter à la main (2026-08-12)

Trois anomalies sont **répétées** dans un bandeau collant en haut du dashboard
(`AlertBanner`, porté par `AppShell` donc présent sur toutes les pages), d'où
elles ne partent **que sur un clic « Résoudre »** de l'opérateur :

| `alert_type` | Ce que ça dit |
|---|---|
| `af60_link_substandard` | Liaison F60 dégradée (capacité/potentiel sous plancher) |
| `switch_port_speed_low` | Vitesse d'un port de switch dégradée |
| `device_flapping` | Équipement d'infra instable (coupures répétées) |

`MANUAL_ACK_ALERT_TYPES` (`alert_constants`) est la liste, et elle est fermée.

⚠️ **Le cycle de vie des incidents n'est PAS touché — c'est la contrainte
posée.** Ces trois types continuent de s'ouvrir tout seuls, de se résoudre tout
seuls au retour à la normale, d'être purgés et de partir sur WhatsApp
exactement comme avant. Le bandeau est un canal **PARALLÈLE** : acquitter une
ligne ne résout aucun incident, et résoudre un incident n'efface aucune ligne.

##### Pourquoi une table dédiée et pas une lecture de `incidents`

Un incident non-disponibilité est **hard-delete** à sa résolution
(`resolve_incidents` — il n'y a pas de vue `/archive`). Un bandeau bâti sur
`incidents` verrait donc sa ligne **s'évaporer dès que le port renégocie à
1 Gb/s**, c.-à-d. sans que personne ait cliqué — l'exact contraire de ce qui est
demandé. La ligne doit **survivre à la résolution automatique de l'incident qui
l'a fait naître**, donc vivre ailleurs (`manual_alerts`).

**Corollaire à ne pas « corriger »** : une ligne du bandeau peut désigner une
anomalie **déjà rétablie**. C'est le but — elle atteste que c'est **arrivé**,
pas que ça dure. `/incidents` reste la vue de ce qui se passe **maintenant**.

##### La règle de récidive tient au POINT D'ACCROCHE

`record_detection` est appelé depuis `incident_service.open_incident`, **après**
son `return existing, False` — donc uniquement quand un incident **nouveau** est
créé. Cette équivalence n'est pas une commodité, c'est la règle voulue :

- anomalie qui **dure** → `open_incident` dédoublonne → **aucune** nouvelle
  ligne (sinon ~1 ligne/minute de poll à acquitter, intenable) ;
- anomalie qui **revient après rétablissement** → nouvel incident → **nouvelle**
  ligne, même si la précédente avait été acquittée. Une récidive est une
  information, et l'avoir écartée hier ne doit pas la masquer aujourd'hui.

⚠️ Remonter l'appel de deux lignes casserait tout ça sans qu'aucun autre test ne
bronche — d'où le test qui vérifie l'**ordre dans le source**
(`tests/test_manual_alert_banner.py`).

⚠️ `record_detection` ne fait **ni flush ni commit** : la ligne partage la
transaction de l'incident. Un rollback qui annule l'incident doit annuler la
ligne, sinon le bandeau signale une anomalie dont plus aucune trace n'existe.

##### Choix délibérés

- **Les 3 types « dégradés », pas leurs variantes « hors service »**
  (`switch_port_down`, `af60_link_down`) : un équipement franchement mort crie
  déjà sur WhatsApp et se voit. Ce bandeau existe pour la **dégradation
  silencieuse**, celle qui passe et repasse sans laisser de trace.
- **Acquittement PARTAGÉ** : un clic retire la ligne pour toute l'équipe.
  `acknowledged_by` n'est donc pas un filtre, seulement la trace de qui a
  cliqué (NULL sur un appel par clé API, qui ne porte aucune identité).
- **Lignes acquittées conservées** (aucun job de rétention) : c'est la piste de
  qui a pris acte de quoi, et le volume est de quelques lignes par jour.
- **Hauteur bornée** : 3 lignes affichées, le reste sous « Voir N autres », et
  `max-h-[45vh]` une fois déplié — le bandeau vit dans l'en-tête collant et ne
  doit jamais recouvrir la page.
- **Rien ne s'affiche quand il n'y a rien** : pas de bandeau vide, pas de place
  réservée.

⚠️ **Au déploiement, les anomalies DÉJÀ ouvertes n'entrent pas dans le bandeau**
(leur incident existe déjà, donc `open_incident` ne les rouvrira pas) : elles
apparaîtront à leur prochaine récidive. Rien à rattraper — elles restent
visibles sur `/incidents`.

### 24 Alert types
| Catégorie | alert_type | Déclencheur |
|---|---|---|
| Disponibilité | `rocket_down` | Ping LTU Rocket échoue ×3 |
| Disponibilité | `switch_down` | Ping Switch échoue ×3 |
| Disponibilité | `device_unreachable` | Ping device générique échoue ×3 |
| Interface | `radio_interface_down` | SNMP : ath0 OperStatus=DOWN |
| Interface | `eth0_down` | SNMP : eth0 OperStatus=DOWN |
| Interface | ~~`cpe_disconnected`~~ | **SUPPRIMÉ le 2026-09-25** (migration `k7f8a9b0c1d2`) : « Rocket LTU sans aucun CPE », incident toujours supprimé (churn abonné) → rien n'en sortait. Secteur mort couvert par `radio_interface_down` / `rocket_down`. `peer_count` reste collecté et affiché |
| Radio | `signal_low` | Signal < seuil warning ou critical |
| Radio | `cinr_low` | CINR < seuil warning ou critical |
| Radio | `ccq_low` | CCQ < seuil warning ou critical |
| Radio | `radio_link_degraded` | Combinaison signal + CCQ dégradés |
| Performance | `high_rx_tx_errors` | Taux d'erreurs delta > seuil |
| Charge AP | ~~`rocket_client_overload`~~ | **SUPPRIMÉ le 2026-09-25** (migration `j6e7f8a9b0c1`). La règle tournait encore mais son incident était supprimé depuis le 2026-06-25 : rien n'en sortait. La saturation d'un Rocket se lit sur **`/capacity`** et dans le **rapport PDF quotidien** : clients **installés** (roster UISP, `uisp_ap_name`) **moins les hors supervision** (même règle que `/access`, renvoyés à part dans `out_of_supervision_clients`) contre la capacité max. Capacité max = **formule** `_rocket_overload_threshold` (base LTU 15 / airMAX 10 à 10 MHz + `rocket_overload_clients_per_10mhz` par +10 MHz, réglable page Seuils) ou override `rockets.max_clients_override` |
| Disponibilité | `device_flapping` | Équipement d'infra qui flappe : > `FLAP_THRESHOLD_24H` (3) incidents de disponibilité sur `FLAP_WINDOW_HOURS` (24 h). **UISP Power exclus** (leurs cycles up/down sur coupure secteur sont normaux → couverts par `mains_power_lost`). Critique. **Pas** un type de disponibilité (se résout/purge normalement). `flap_detection_job` |
| Power | `battery_internal_low` | **Batterie INTERNE (Li-Ion UPS) < `BATTERY_INTERNAL_CRITICAL_PCT` (50%)** → critique + notif immédiate. Pas de message de rétabli (fermeture silencieuse). `power_poll_job` |
| Power | `battery_external_low` | **Batterie EXTERNE (banc plomb) < `BATTERY_EXTERNAL_CRITICAL_PCT` (30%)** → critique + notif immédiate. Pas de message de rétabli. `power_poll_job` |
| Power | `uisp_power_unreachable` | ⚠️ **Plus émis depuis 2026-06-11** : un UISP Power down est couvert par `device_unreachable` (ping). Type conservé pour le journal/legacy ; le job ferme silencieusement les incidents legacy. |
| Power | `battery_low_warning` / `battery_low_critical` | ⚠️ **Plus émis depuis 2026-06-11** (remplacés par `battery_internal_low` / `battery_external_low`). Fermés silencieusement par le job. |
| Power | `voltage_anomaly` | ⚠️ **Plus émis depuis 2026-06-11** (politique UISP Power : seules les 2 alertes batterie + down). Fermé silencieusement. |
| Power | `mains_power_lost` | Coupure secteur (SOMELEC) : UISP Power passé sur batterie (≥ `MAINS_LOSS_THRESHOLD` cycles). **Affiché dans /incidents mais NON notifié** (hors `WHATSAPP_ALERT_TYPES`). `power_poll_job` / `_evaluate_mains_power` |
| Switch | `switch_port_down` | Port **surveillé** DOWN. Un incident par switch listant tous les ports fautifs et l'équipement câblé sur chacun. Critique → WhatsApp immédiat |
| Switch | `switch_port_speed_low` | Port **surveillé** UP mais vitesse négociée < `port_min_speed_mbps` (1000). Même forme (1 incident/switch, ports + équipements + vitesses dans le message). `ifSpeed` = 0 (cage SFP) ⇒ ignoré : un débit inconnu n'est pas un débit dégradé. Critique → WhatsApp immédiat |
| Transit | `transit_unavailable` | (réservé) |
| Transit | `lr_no_transit` | SSH OK mais ping internet échoue depuis LTU LR |
| Transit | `lr_latency_high` | Latence moyenne LR → `8.8.8.8` ≥ `LR_LATENCY_CRITICAL_MS` (défaut 100 ms) sur 3 cycles → critique |
| Lien client | `lr_link_substandard` | Incident **consolidé** per-LR — seuils par famille radio. LTU : potentiel < 50 % / capacité < 60 Mbps / RX < ×6 → critical. airMAX : potentiel < 40 % / capacité < 60 Mbps / RX < ×4 → critical, 4 ≤ RX < 6 → warning. Anti-flap : 5 cycles. |
| Config | `lr_bridge_mode_misconfig` | LR détecté en mode bridge (au lieu de routeur) → le blocage client ne peut pas fonctionner ; l'opérateur doit reconfigurer le LR en routeur via airOS |
| Backhaul | `af60_link_saturated` | Backhaul AF60 **plein** : occupation en temps d'antenne (`link_occupancy_pct`) ≥ `AF60_OCCUPANCY_WARNING_PCT` (75 %) → warning, ≥ `AF60_OCCUPANCY_CRITICAL_PCT` (90 %) → critique. Anti-flap 4 cycles. ⚠️ **NON notifié** — hors `WHATSAPP_ALERT_TYPES` (décision opérateur du 2026-08-12) : incident en base + affichage `/incidents` + courbe, mais aucun envoi, le temps de caler les seuils sur du vécu. ⚠️ **Orthogonal à `af60_link_substandard`** : celui-là dit que le tuyau a **rétréci**, celui-ci qu'il est **plein**. Un lien à 1,9 Gb/s de capacité passe tous les planchers et peut être saturé. Voir **Occupation d'un backhaul AF60** |

### API Endpoints
| Méthode | Chemin | Auth | Description |
|---|---|---|---|
| GET | `/api/v1/health` | Non | Health check + test DB |
| GET | `/api/v1/devices` | Oui | Liste des équipements |
| POST | `/api/v1/devices` | Oui | Ajouter un équipement |
| GET | `/api/v1/devices/{id}` | Oui | Détail équipement |
| PUT | `/api/v1/devices/{id}` | Oui | Modifier équipement |
| DELETE | `/api/v1/devices/{id}` | Oui | Supprimer équipement |
| GET | `/api/v1/devices/{id}/metrics/latest` | Oui | Dernières métriques (dashboard) |
| GET | `/api/v1/devices/{id}/lan-devices` | Oui (droits de lecture d'un équipement) | **Appareils branchés derrière un CPE abonné** (section « Appareil connecté sur ce CPE » de la fiche, juste après les informations générales) : `ip`, `mac`, `vendor`, `hostname`. ⚠️ **Lecture LIVE par SSH sur le CPE** (table ARP `eth0`/`eth0.1`/`br1` + baux `/tmp/dhcpd.leases`) : le routeur de cœur ne voit que la MAC du CPE (mode routeur, LAN 172.16.x). Lecture seule, cache 30 s, 4 sessions SSH simultanées max, jamais de `refreshInterval` côté page. ⚠️ **« Modèle » = fabricant + nom DHCP, pas un modèle exact** : aucune source ne le donne. Fabricant d'après le préfixe MAC (registre IEEE embarqué `data/oui_vendors.json.gz`, régénéré par `scripts/build_oui_db.py` — rien n'est téléchargé à l'appel) ; MAC « aléatoire » (bit local-admin, téléphones récents) = `random_mac: true`, `vendor: null`, **jamais un fabricant inventé**. CPE hors ligne / en bridge / sans identifiants ⇒ `ok: false` + `message`, pas d'erreur HTTP. `lan_devices_service`, `tests/test_lan_devices.py` |
| GET | `/api/v1/devices/{id}/metric-history` | Oui | **Historique d'une courbe d'un équipement** (graphes « Plus d'infos » de la fiche). `?metric=` (clé de `GRAPH_METRICS`, **allowlist** — sinon 422 ; jamais passé au SQL) + soit `?period=24h\|7d\|30d`, soit `?start=&end=` (`YYYY-MM-DD` UTC, **fin incluse**, les deux ensemble sinon 422 — même convention que `/clients/consumption`) ; la plage l'emporte sur `period`. Renvoie `points[]` (avg/min/max/sample_count par bucket) + `bin_seconds` + `label`/`unit` + `threshold` et `threshold_direction` (`max` = alerte au-dessus (latence), `min` = alerte en dessous (capacité) ; seuil **effectif**, donc le graphe trace la même ligne que l'alerting) + `available_metrics` (les courbes que ce device possède). Série **vide** (pas une erreur) si pas d'historique. `lr_metric_history_service` |
| POST | `/api/v1/devices/{id}/check-ssh` | Oui | Test SSH vers le device |
| POST | `/api/v1/devices/{id}/check-ping` | Oui | Ping internet via SSH depuis le device |
| POST | `/api/v1/devices/{id}/block-client` | Oui | Bloque l'accès internet du client via SSH — body `mode`: `full` (shutdown port LAN) ou `whatsapp_only` (filtre iptables WhatsApp+DNS) |
| POST | `/api/v1/devices/{id}/unblock-client` | Oui | Rétablit l'accès internet complet du client (port LAN remonté + filtre WhatsApp retiré) |
| GET | `/api/v1/network-uptime/downtime-log` | **uptime/dashboard/reports/sites** | **L'historique DATÉ des pannes** : pour `?start=&end=` (ISO-8601), chaque équipement d'infra tombé au moins une fois, et pour chacun ses épisodes (`started_at`, `ended_at`, `duration_seconds`, `is_ongoing`) + `site`, `availability_pct`, `longest_episode_seconds`. ⚠️ **Fusion du flapping** : deux coupures séparées de moins de `merge_gap_seconds` (défaut **300 s**) comptent pour UN épisode marqué `flap_count > 1` (et `flaps[]` porte les cycles bruts) — sans quoi un lien qui bat 50× dans l'heure produirait 50 pannes. ⚠️ **Les LR abonnés en sont absents par nature** : un LR qui tombe est une panne côté client et n'ouvre aucun incident, donc rien ne permet de la reconstituer. Ne peut lire QUE les types de `AVAILABILITY_ALERT_TYPES`, seuls incidents conservés après résolution. `network_uptime_service`. Voir **Journal des coupures** |
| GET | `/api/v1/network-uptime/window-report/pdf` | **uptime/dashboard/reports/sites** | **Rapport PDF des coupures de TOUS les sites sur une TRANCHE HORAIRE** répétée chaque jour de la période (bouton « Rapport PDF par tranche horaire » de `/downtime-log`). `?start=&end=` (`YYYY-MM-DD` UTC, fin **incluse**, **92 j au plus**) + `?from_hour=&to_hour=` (0-23, défaut **0 → 8**) ; `to_hour < from_hour` = la tranche **enjambe minuit** (22 → 6), `from_hour == to_hour` = 422. ⚠️ **Règle de comptage (décision opérateur 2026-09-24)** : une coupure n'est comptée que si elle **COMMENCE dans la tranche**, et sa durée comptée s'arrête à la fin de la tranche — une coupure de 23 h 30 n'entre pas dans 00 h → 08 h. Un site **déjà coupé à l'ouverture** n'est pas compté. ⚠️ La fusion anti-flapping (5 min) se fait **à l'intérieur** de la tranche, sinon une coupure de 00 h 02 serait avalée par un épisode ouvert à 23 h 58. Mêmes règles que le journal : panne de site = coupure de son **switch** (dispo = pire switch), **tous** les sites à switch listés même sans panne. ⚠️ **PDF volontairement dépouillé** (décisions opérateur 2026-09-24) : **switches seulement**, un seul tableau **Site / Pannes / Temps coupé** sous un résumé — ni détail tranche par tranche, ni disponibilité, ni tranches touchées, ni annexe, ni texte d'explication. La fusion à 5 min s'applique toujours. Tranche en cours ramenée à maintenant. `night_outage_report_service`, verrouillé par `tests/test_night_outage_report.py` |
| GET | `/api/v1/network-uptime/site-summary` | **uptime/dashboard/reports/sites** | Cumuls **par site** (nombre de pannes + temps de coupure) pour les graphes « Pannes par site » du tableau de bord et de `/reports`. Tout en SQL (`fn_site_outage_summary`). ⚠️ Applique la **même règle** que la page : les pannes d'un site sont celles de son **switch** ; `extra_devices` porte le surplus des équipements tombés au-delà de lui |
| GET | `/api/v1/incidents` | Oui | Liste incidents (filtres: status, severity, device_id, alert_type) — lecture seule |
| GET | `/api/v1/incidents/{id}` | Oui | Détail incident — lecture seule |
| GET | `/api/v1/manual-alerts` | Oui | **Anomalies en attente d'acquittement** — le contenu du bandeau du dashboard, la plus récente d'abord (`alerts[]` + `count`). Liste **vide** = pas de bandeau du tout. Voir **Bandeau d'anomalies à acquitter** |
| POST | `/api/v1/manual-alerts/{id}/acknowledge` | Oui | **Retire une anomalie du bandeau, pour TOUTE l'équipe** (l'acquittement est partagé, pas personnel). Idempotent : le premier clic est celui qui compte, deux onglets ne se disputent pas la paternité. ⚠️ **Ne résout AUCUN incident** — le cycle de vie de l'incident correspondant est inchangé (ouverture, résolution automatique au retour à la normale, purge, notification WhatsApp). 404 si l'id n'existe pas |
| GET | `/api/v1/system` | Oui | Infos système (version, uptime scheduler) |
| GET | `/api/v1/access-control/permissions` | **admin.access** | **Le catalogue de TOUT ce que le système sait faire** — groupes, libellés, descriptions, et la nature de chaque droit (`page` = voir une interface / `data` = voir un bloc d'information à l'intérieur d'une page autorisée / `action` = poser un geste). C'est la liste que l'administrateur coche pour définir un profil, et le frontend n'en garde **aucune copie en dur** : ajouter une permission à `core/permissions.py` la rend cochable sans toucher au dashboard |
| GET | `/api/v1/access-control/profiles` | **admin.access** | Les profils et leurs droits. ⚠️ Le profil **système** rend le catalogue ENTIER, pas sa colonne (vide) — sinon l'écran afficherait l'administrateur comme n'ayant aucun droit |
| POST | `/api/v1/access-control/profiles` | **admin.profiles** | Créer un profil. **422** sur une clé de permission inconnue (délibérément plus strict que la relecture, qui ignore en silence : un `fai.blok` mal orthographié rendrait « enregistré » sans avoir donné le droit) · **409** nom déjà pris |
| PUT | `/api/v1/access-control/profiles/{id}` | **admin.profiles** | Modifier un profil. **409** sur le profil système (verrouillé : il détient tout par construction) |
| DELETE | `/api/v1/access-control/profiles/{id}` | **admin.profiles** | Supprimer un profil. **409** s'il est système, ou **encore porté** par des comptes (le message donne leur nombre) |
| GET | `/api/v1/access-control/users` | **admin.access** | Les comptes et le profil de chacun |
| POST | `/api/v1/access-control/users` | **admin.users** | Créer un compte. `profile_id` **obligatoire** : un compte sans profil n'a aucun droit et se connecterait sur un écran vide. **409** identifiant déjà pris |
| PUT | `/api/v1/access-control/users/{id}` | **admin.users** | Nom affiché, activation, profil. Le `username` n'y figure **pas** (il porte l'historique du compte). Changer le profil ou désactiver **révoque les sessions**. **409** sur le dernier administrateur actif, ou si l'auteur se retire à lui-même l'administration |
| POST | `/api/v1/access-control/users/{id}/password` | **admin.users** | Réinitialiser un mot de passe (geste d'administrateur). Révoque toutes les sessions du compte — sinon, sur un mot de passe qui a fuité, le geste serait annulé |
| DELETE | `/api/v1/access-control/users/{id}` | **admin.users** | Supprimer un compte. **409** sur son propre compte ou sur le dernier administrateur actif |
| POST | `/api/v1/system/test-whatsapp` | Oui | Diagnostic WhatsApp (Ultramsg) — envoie un message de test au groupe `WHATSAPP_GROUP_ID` |
| GET / POST | `/api/v1/client-broadcasts` | **broadcast.view** / **broadcast.send** | **Message WhatsApp aux clients** (page `/broadcast`). `GET` = les derniers envois + compteurs (`pending`/`sent`/`failed`/`cancelled`) + `running_id`. `POST` (`audiences` ⊂ `active`/`blocked`/`out_of_supervision` — **union**, mêmes règles que `/access` — + `message`, 4000 car. max) **n'envoie rien lui-même** : il FIGE les destinataires (`client_broadcast_recipients`) et le `client_broadcast_job` écrit ensuite aux clients. **409** si un envoi est déjà en cours (un double clic écrirait deux fois à chaque client), si WhatsApp n'est pas configuré, ou si aucun numéro. ⚠️ Le numéro est lu dans le **NOM du LR** (8 chiffres, préfixe 2/3/4, `extract_phone`) — aucun n'est deviné ; un numéro partagé par plusieurs LR ne reçoit qu'**un** message. `POST /preview` (même corps sans message) = combien recevraient, les doublons, et les **clients sans numéro** (non prévenus). `GET /{id}` = détail + liste des échecs avec leur raison. `POST /{id}/retry-failed` = remet en file **les seuls échecs** (jamais un client qui a déjà reçu le message ; refusé pendant un envoi en cours). `POST /{id}/cancel` = ce qui n'est pas parti ne partira pas. `client_broadcast_service` |
| POST | `/api/v1/uisp/assign` | **Assign** | Clé **dédiée `UISP_ASSIGN_API_KEY`** (router `uisp_assign.py` séparé, `require_uisp_assign_client`) : scellée à cette seule route — n'ouvre **pas** `/uisp/sync`, ni block/unblock ; repli accepté sur l'auth normale (master `API_KEY` / session). ⚠️ **Consommée en HTTPS** : le port 80 renvoie un `301`, et une redirection **convertit un POST en GET et détruit le corps JSON** → `405` (prouvé en journal le 2026-08-11 : `POST … 301` puis `GET … 405`, même seconde, même client). C'est pourquoi `/fai/verify` (un GET) tolère `http://` et pas cette route. `location ^~ /api/v1/uisp/assign` dédiée dans nginx : `proxy_read_timeout` **120 s** (la pose de la clé UISP passe par SSH ; à 30 s le client reçoit un 504 sur une adoption **réussie**) et zone de débit `uisp_assign` 120 r/min (les adoptions arrivent par lots). Doc d'intégration : `docs/api-uisp-assign.md`. **Associe un équipement à un client CRM** — body `mac` + `crm_client_id`, plus `crm_service_id` **uniquement** si le client a plusieurs services. Équivalent du formulaire UISP (chercher la MAC en « unknown », choisir le client). Si l'équipement est absent du contrôleur, sa clé lui est posée d'abord, puis l'API **attend qu'il se déclare** (sondé toutes les 5 s, **60 s au plus**) et l'**associe dans le même appel** — sinon `pending_registration: true` + `retry_after_seconds` (2026-09-11 : le 10/09, un équipement adopté en 9 s recevait `pending_registration` sans que le rattachement soit tenté). ⚠️ Attente bornée par un **budget GLOBAL** `CALL_BUDGET_S` (100 s depuis le début de l'appel) : la pose de clé attend déjà jusqu'à 45 s l'adoption, et 45 + 60 dépassait les 120 s du proxy → 504 sur une association réussie ; un test relit `nginx.conf` pour que les deux ne divergent pas. **Contrat de réponse STABLE** (2026-09-11) : `assigned`, `pending_registration`, `retry_after_seconds` et `error_code` dans **toutes** les réponses, succès comme erreur ; `error_code` = identifiant stable, table `ERROR_CODES` de `uisp_assign.py` (**source unique** du statut HTTP d'une erreur). **Additif** : le `detail` historique des erreurs et les statuts HTTP sont conservés à l'identique ; les 401/422 levés AVANT l'endpoint passent aussi dans l'enveloppe via `_StableErrorRoute`, **locale** à ce router (le reste de l'API garde le format FastAPI). ⚠️ `pending_registration` n'était présent **que** lorsqu'il valait vrai — il l'est désormais toujours. ⚠️ Une erreur fait un **rollback** explicite : l'ancienne HTTPException le déclenchait via `get_db`, alors que rendre une réponse aurait COMMITTÉ. Rapport étape par étape. 400 `invalid_mac` · 404 `crm_client_not_found` / `crm_service_mismatch` / `device_not_found` · **409 `multiple_services`** (services renvoyés) · **409 `device_already_assigned`** (détenteur renvoyé : `current_crm_client_id` + `current_client_name` ; **`force: true`** pour passer outre, `reassign` reste accepté comme ancien nom) · 502 `device_unreachable` (échec SSH — surtout pas un 404) · 403 `uisp_write_forbidden`. ⚠️ Changer `ERROR_CODES` ou les clés toujours présentes = changer le contrat d'un tiers : verrouillé par `tests/test_uisp_assign_contract.py`, historique dans `docs/api-uisp-assign.md`, **prévenir l'équipe avant de déployer**. Voir **Association client CRM** |
| POST | `/api/v1/uisp/sync` | Oui | Import des équipements d'infra depuis le contrôleur UISP (`?dry_run=true` = prévisualisation sans écriture). Renvoie un résumé (créés/màj/ignorés + échantillon) |
| GET | `/api/v1/network-capacity` | Oui | ⚠️ Soumis au droit `capacity.totals` : sans lui, `families` passe à `null`, les agrégats `ltu`/`airmax` de chaque site sont réduits à leur seul **taux d'occupation** (`load_pct`), et `rockets[]` est **réduit aux SATURÉS** — sinon le compte de clients de chaque Rocket redonnerait le total par un `reduce`. Voir **`capacity.totals`**. Capacité clients : par famille (LTU/airMAX) et par site, clients **installés supervisés** (roster UISP, **hors supervision exclus** — nombre exclu dans `out_of_supervision_clients` par Rocket) vs capacité max. Rockets sans largeur connue exclus des totaux (`unknown`). `network_capacity_service`. Inclut aussi la clé **`infra`** (`site_infra_service.get_site_infra_capacity`) : budget d'équipements infra par site (Rockets+AF60+PTP) vs `SITE_INFRA_MAX`, avec marge `remaining` signée |
| GET | `/api/v1/network-topology` | Oui | **Graphe INTER-SITES** (le maillage des backhauls). **Servi depuis NOTRE base — zéro appel au contrôleur.** Le câblage vient de la table `site_links` (rapatrié 1×/jour par `site_topology_sync_job`) ; la **santé** de chaque liaison est relue **en direct** depuis `devices`/`device_metrics`. Renvoie `synced_at` (date du **câblage** — l'état, lui, est de maintenant), `sites[]` (`depth` = couche, `parent`, `degree`, `reachable`, **`device_count`/`device_down_count`** = le compteur « 14/1 », **`is_down`** = site ENTIÈREMENT tombé, le seul cas qui rougit ses liaisons, **`occupancy_pct`/`saturated`** = occupation de sa liaison la plus chargée — voir **Occupation d'un backhaul AF60**), **`latitude`/`longitude`/`position_source`** = position du pylône, jointe depuis `site_locations` sur la chaîne **exacte** du nom de site — `null` quand elle est inconnue, jamais devinée), `edges[]` (une **liaison logique** par paire de sites, portant 1..n `links[]` physiques, `redundant`, `is_tree_edge`, `health`), **`routes`** (indexé par site : `role` (`decider`/`child`/`root`) + `exits` + `decider`, `best_id` + `best_reason`, et par chemin `hops[]` / `headroom_mbps` / `max_rate_mbps` / `bottleneck` (le maillon de plus petite MARGE, pas le plus occupé) / `coverage` / `usable`. **Tous** les chemins sont rendus — c'est l'UI qui replie. Voir **Routes vers Internet**), `layout` (`components`, `orphan_sites`, `unreached_sites`, `extra_edges`) et `stats` (dont `routes_truncated_sites`). `?root=` sinon `TOPOLOGY_ROOT_SITE`. `available:false` tant que le câblage n'a jamais été synchronisé — carte **absente** plutôt que vide (une carte vide se lit comme un réseau sans liaisons). Voir **Topologie inter-sites** |
| GET | `/api/v1/network-topology/export/word` | Oui | **Cartographie des sites en document Word**, une ville par page (A4 portrait). Même source que la page — `site_links` + `site_locations`, lus à l'instant de l'appel. Le rendu des images part dans un **thread** (`asyncio.to_thread`) : composition PIL de ~1 s sur un fond de 2000 px, la laisser sur la boucle bloquerait tout le process API. **409** si le câblage n'a jamais été synchronisé, **503** si un fond de carte ou la police manquent dans l'image (défaut d'installation, pas une erreur de données). `site_map_service`. Voir **Cartographie des sites en Word** |
| POST | `/api/v1/network-topology/sync` | Oui | **Rapatrie le câblage maintenant** (le seul chemin de ce module qui parle à UISP), sans attendre le job quotidien — après une intervention terrain. **502** si le contrôleur est injoignable ; la table reste alors intacte |
| GET | `/api/v1/traffic/top-destinations` | Oui | **Volume** Internet par opérateur/CDN (ASN) sur `?period=24h\|7d\|30d` : SUM(down/up) GROUP BY asn depuis `traffic_dest_stats`, trié par total + part %. `traffic_service.get_top_destinations` |
| GET | `/api/v1/traffic/throughput` | Oui | **Débit** (Gb/s) par opérateur sur le dernier bucket : descendant/montant Mbps + part du download. Montre le partage de la bande passante WAN en direct. `traffic_service.get_throughput` |
| GET | `/api/v1/traffic/throughput-history` | Oui | **Historique de débit** descendant par opérateur sur `?period=1h\|6h\|24h` : re-bin des buckets 1 min (top-N opérateurs + « Autres »), séries alignées pour un graphe d'aires empilées. `traffic_service.get_throughput_history` (SQL `date_bin`) |
| POST | `/api/v1/devices/{id}/enroll-uisp` | Oui | **Enrôle un LR dans UISP** en posant la clé du contrôleur par SSH (sans reboot ni coupure). `ok` = contrôleur ayant **adopté** l'équipement, constaté sur l'équipement. Sans effet sur un LR déjà provisionné pour ce contrôleur ; body `force` passe outre (clé orpheline seulement — sur un équipement sain, forcer le dé-enrôle). 409 si `UISP_DEVICE_KEY` absente. Cf. **Enrôlement UISP** |
| POST | `/api/v1/access-diagnostics/enroll-uisp` | Oui | Même chose **en lot** sur les LR vus par radio mais absents de UISP. Body `lr_ids` (vide = toute la population) + `force`. Séquentiel, concurrence SSH bornée : compter jusqu'à 45 s par équipement |
| GET | `/api/v1/access-diagnostics` | Oui | **Deux anomalies d'accès abonné** : `ssh_refused` (LR encore `up` dont `lrs.ssh_status` ∈ {`auth_failed`,`ssh_disabled`,`host_key_mismatch`}) + `radio_not_in_uisp` (LR `last_discovered_at`≠NULL **et** `uisp_synced_at`=NULL = vu par radio mais non provisionné dans UISP) + `counts`. `access_diagnostics_service` |
| POST | `/api/v1/content-filter/block` | **Content** | **Rend une ou plusieurs plateformes INACCESSIBLES à un abonné**, par **MAC** de son LR — l'API du filtre de contenu pour un système tiers. Body `mac` + `platform` (une clé `"tiktok"` **ou** une liste) + `user` (agent, facultatif). Accepte **`adult`** (contenu 18+), cumulable avec les autres dans le même appel — pseudo-plateforme routée vers `block_adult`, jamais vers les catégories (voir **Filtre de contenu par plateforme**). Clé **dédiée `CONTENT_BLOCK_API_KEY`** (router `content_filter.py` séparé) : ne retombe **pas** sur l'auth `/fai` — filtrer et couper sont deux pouvoirs distincts. ⚠️ **CUMULATIF** (contrairement à `PUT /devices/{id}/content-block`, qui prend l'ensemble complet) : l'appelant n'a pas à connaître ni réémettre l'état courant, qu'un opérateur a pu changer depuis le dashboard. ⚠️ Une plateforme **inconnue est refusée (400)**, jamais ignorée. Réutilise `set_content_block` (donc SSH sur le LR, intention persistée, ré-appliquée à 120 s). `ok` reflète l'**application**, pas la prise en compte. 400 MAC/plateforme invalide · 404 MAC inconnue · 409 LR en bridge **ou** dernière plateforme autorisée d'un client en `allowlist`. ⚠️ **Location nginx dédiée** (`location ^~ /api/v1/content-filter/`) : `proxy_read_timeout` **120 s** au lieu des 30 s généraux — poser un filtre ouvre une session SSH, et sous batch attend son tour dans la file (10 en parallèle) ; à 30 s l'appelant reçoit un 504 sur un filtre RÉELLEMENT appliqué (piège déjà corrigé sur `/fai` puis `/uisp/assign`). Zone de débit `content_filter` 120 r/min. Servie sur la VIP `.229`, **pas** sur le listener public `.233` (restreint à `/fai`). Voir **Filtre de contenu par plateforme** |
| POST | `/api/v1/content-filter/unblock` | **Content** | Rend les plateformes de nouveau accessibles. Cumulatif lui aussi : les autres filtres du client ne bougent pas. Aucun filtre actif = succès **sans session SSH** |
| GET | `/api/v1/content-filter/status` | **Content** | Filtre actuel d'un abonné par `?mac=` (lecture seule, ne touche pas au LR). `blocked_platforms` = ce qui est **effectivement injoignable**, quelle que soit la direction |
| GET | `/api/v1/content-filter/platforms` | **Content** | Catalogue des plateformes filtrables (clé, libellé, domaines, **`mechanism`**) — **à lire plutôt qu'à coder en dur** côté appelant : les jeux de domaines sont ajustables par env, et une clé ajoutée devient utilisable sans changement chez le tiers. `mechanism` vaut `domains` (empoisonnement DNS des domaines listés) ou **`upstream_resolver`** (bascule du résolveur amont) — il existe pour **`adult`**, dont `domains` est vide **par nature** : sans ce champ, un `domain_count: 0` se lit comme une clé inerte et l'appelant conclut à un défaut de configuration chez nous |
| POST | `/api/v1/fai/block` | FAI | Bloque un client par **MAC** de son LR (système de paiement). Body `mac` + `reason` + `mode` (`full`/`whatsapp_only`) + **`user`** (l'**agent** à l'origine de l'ordre — cf. **Agent d'une action FAI**). Même mécanisme que `/devices/{id}/block-client`, indexé par MAC. 409 si LR en bridge |
| POST | `/api/v1/fai/unblock` | FAI | Débloque un client par **MAC** de son LR. Body `mac` + **`user`** (idem). ⚠️ **Solde CRM vérifié AVANT toute action** (`crm_balance_service`, 2026-10-14, règle du 2026-10-20) : on débloque si **dû (`accountOutstanding`) − prix des AUTRES abonnements du client encore coupés chez nous ≤ `UNBLOCK_MAX_OUTSTANDING` (150)** — un client a droit à autant d'abonnements actifs qu'il en a payé. « Encore coupés » = les autres LR du même `uisp_crm_client_id` avec `client_blocked`, plafonnés à abonnements − 1 ; prix = `totalPrice` CRM, rattachement antenne ↔ abonnement par site UISP **seulement si les prix diffèrent** (introuvable ⇒ 503). Dû ≤ 150 ⇒ débloqué sans rien lire d'autre. ⚠️ Les FACTURES ont été écartées : le CRM regroupe les abonnements d'un client sur une facture et n'enregistre le paiement que par facture. Sinon ⇒ **409 `outstanding_balance`** (`detail` porte `outstanding`, `blocked_services`, `covered`), solde invérifiable (CRM injoignable, illisible, client introuvable, `CRM_API_KEY` absente) ⇒ **503 `crm_unavailable`** — fermé par défaut ; `detail` est alors un objet (`error_code`, `message`, `crm_client_id`, `outstanding`, `blocked_services`, `covered`, `threshold`). Abonné **sans** `uisp_crm_client_id` ⇒ débloqué sans contrôle. **`force: true`** (2026-10-20) saute le contrôle — le CRM n'est même pas interrogé — et marque la ligne du journal **« FORCÉ (solde non contrôlé) »** + WARNING applicatif ; défaut `false`. Même contrôle sur `POST /devices/{id}/unblock-client` (sans option `force`) (bouton du dashboard, `detail` en chaîne). Un refus ne touche ni la base, ni le LR, ni le routeur, et est journalisé `BALANCE_KO` (« Solde impayé » sur `/fai-journal`). Le rejeu automatique d'un déblocage déjà accordé (`unblock_pending`) ne repasse **pas** par le contrôle. Verrouillé par `tests/test_unblock_crm_balance.py` |
| GET | `/api/v1/fai/status` | FAI | État de blocage actuel d'un client par **MAC** (lecture seule, ne touche pas au LR) |
| GET | `/api/v1/router-rules` | Oui | **Ce que le ROUTEUR DE CŒUR porte vraiment** — les règles `chain=forward action=drop` ciblant une MAC, lues **en direct** par l'API RouterOS à chaque appel (aucun cache, aucun job). Auth normale (**pas** la clé FAI : le système de paiement demande des coupures, il ne lit pas l'état du réseau). Chaque règle est **croisée avec l'inventaire** (nom/site/IP) et avec l'intention en base → `state` : `expected` (coupure voulue), **`unexpected`** (la base ne veut plus couper ce client : il a payé et reste hors ligne), `unknown` (MAC hors inventaire — système historique, ou LR déprovisionné). Plus l'écart **inverse** dans `missing[]` : la base croit le client coupé par le routeur, le routeur n'a rien → il navigue. Ces deux écarts sont invisibles autrement, le renforcement ne parlant au routeur que **sur transition**. `origin` (`supervisor`/`legacy`) vient de la marque du commentaire (`mikrotik_service.is_supervisor_comment`) — un indice, pas une preuve. **502** si le routeur est configuré mais injoignable : une liste vide se lirait « aucun client bloqué ». `available:false` = repli désactivé. **Lecture seule** (retirer une règle ici serait annulé par le renforcement au cycle suivant). `router_rules_service` |
| GET | `/api/v1/fai/verify` | **Verify** | **Contrôle pré-vol LIVE d'un LR par MAC** pour un système tiers. **Teste l'équipement en direct par SSH au moment de l'appel** (PAS les colonnes de sonde) : `ssh_service.verify_lr_live` ouvre une session avec le mot de passe attendu **uniquement** (`fai_expected_lr_ssh_password`, défaut `A2HQ@87654321`, pas de fallback) et lit `netmode` dans `system.cfg` sur la même session. La seule lecture DB est la résolution MAC → équipement (IP/nom/creds). **Clé API DÉDIÉE `LR_VERIFY_API_KEY`** (router `fai_verify.py` séparé, `require_verify_client`) : scellée à cette seule route — n'ouvre pas block/unblock/status ; repli accepté sur l'auth /fai (FAI_API_KEY / master / session). 4 contrôles : **existe** (sinon `KO`, `name=null`, **200 pas 404**), **ssh_active** (poignée de main SSH aboutit maintenant), **password_valid** (auth live réussie avec `A2HQ@87654321` — distinct de ssh_active : daemon qui répond mais mauvais mdp ⇒ ssh_active=true/password_valid=false), **router_mode** (`netmode=="router"` en direct — **même clé sur LTU et airOS**, valider sur `netmode` PAS sur les `bridge.*` internes VLAN). ⚠️ **LR éteint / SSH injoignable ⇒ `KO` ssh_active=false** (un live ne se prononce pas sur ce qu'il ne joint pas) ; l'appel dure une poignée de main SSH (quelques s). Renvoie `ok`/`status` (`OK`/`KO`) + `name` + `reason` + `checks{}` + brut `ssh_status`/`topology_mode`/`ssh_checked_at` (= instant du test). 400 si MAC mal formée |
| GET | `/api/v1/client-signal` | **Signal** | **Qualité de connexion d'un abonné par MAC** de son LR, pour un système tiers. Deux verdicts de nature DIFFÉRENTE dans la même réponse, et c'est le point à ne pas confondre : le **signal** (`quality` : `excellent` ≥ -65 / `bien` / `moyen` / `faible` < -80 dBm) est lu de la **dernière valeur en base** — instantané mais **daté**, d'où `measured_at` — tandis que la **latence** (`latency_quality` : `excellent` < 80 ms / `tres_bien` / `bien` / `mauvaise` / `catastrophique` ≥ 150) est **mesurée EN DIRECT à l'appel** (session SSH sur le LR + 5 pings de 56 o vers `lr_latency_target`). ⚠️ **Appel lent — 6-15 s**, davantage sur un lien en perte : prévoir le timeout client, et **séquencer** un lot plutôt que de le paralléliser (la file SSH est partagée avec les sondes de supervision). ⚠️ Mesure impossible ⇒ `indetermine` **avec la raison** dans `latency_message`, **jamais 0 ni valeur inventée** — un tiers doit pouvoir distinguer « lien mauvais » de « rien mesuré ». **Clé API DÉDIÉE `CLIENT_SIGNAL_API_KEY`** (`require_client_signal_client`) : scellée à cette seule route, **sans repli** sur l'auth `/fai` ni sur `/content-filter`. ⚠️ **Location nginx dédiée** (`location ^~ /api/v1/client-signal`) : `proxy_read_timeout` **120 s** au lieu des 30 s généraux — à 30 s l'appelant reçoit un 504 sur une mesure RÉELLEMENT faite (piège déjà corrigé sur `/fai`, `/uisp/assign` puis `/content-filter`). Zone de débit `client_signal` 120 r/min. Servie sur la VIP `.229`, **pas** sur le listener `.233`. Porte aussi `site_name` / `site_status` (règle de `/site-status`, via `site_status_service.get_site_status` — jamais recopiée ; `null` = site inconnu ou sans switch) `rocket_name` (copie plate de `rocket.name`, renseignée même site en panne) et **`rocket_status` renseigné UNIQUEMENT si le site est `up`** (`gated_rocket_status` : site en panne ⇒ la cause est le site ; Rocket connu de nom seul ⇒ `null`). Champs ADDITIFS : `rocket.status` reste inchangé. 400 MAC mal formée · 404 aucun LR avec cette MAC. Doc d'intégration : `docs/api-client-signal.md`. `client_signal_service` ⚠️ **Champ AJOUTÉ `lan_devices`** (2026-12-10, **en fin de réponse** — le contrat existant n'a pas bougé) : appareils branchés sur le LAN du CPE (`ip`, `mac`, `vendor`, `random_mac`, `hostname`), lus par `lan_devices_service` (même lecture que la fiche équipement), lancée **en parallèle** de la latence (n'allonge pas l'appel), plafonnée à 25 s, **ne lève jamais** : échec = `ok:false` + `message`. `ok:false` ≠ « aucun appareil ». Verrouillé par `tests/test_client_signal_lan_devices.py` (noms et ordre des champs existants figés) |
| GET | `/api/v1/site-status` | **Sites** | **État courant de chaque site pour un système tiers** : `{"sites":[{"site":"A2 AT1","status":"up","devices_up":13,"devices_down":1}, …]}`. `devices_up`/`devices_down` = équipements d'INFRA du site, même périmètre que le « 14/1 » de `/topology` (`INFRA_SITE_DEVICE_TYPES`, importé ; LR exclus ; `unknown` dans aucun des deux) — ils ne décident PAS du statut. Règle du **Journal des coupures** : un site est `down` quand son **switch** est `down` (plusieurs switches → un seul tombé suffit) ; `unknown` n'est pas une panne ; un site **sans switch n'est pas listé** ; nom rendu tel qu'en base. Lecture en base, une requête. Clé dédiée `SITE_STATUS_API_KEY` (`require_site_status_client`), session = droit `uptime.view`. Doc : `docs/api-site-status.md`. `site_status_service` |
| POST | `/api/v1/antennas/delete` | **Ticketing** | **Supprime une antenne abonnée** (par MAC) de UISP (`DELETE /devices/{id}`, token d'écriture) **puis** de notre base (`session.delete`, cascade) — UISP d'abord : un refus du contrôleur ne laisse rien bougé. Clé dédiée `TICKETING_API_KEY`. ⚠️ Garde-fous (`antenna_lifecycle_service`) : MAC d'**infra** refusée (`not_a_client_antenna` — en base `device_type != lr`, côté UISP `classify_device` ; un AF60 annonce `role=station`), antenne **en ligne** refusée sauf `force` (`device_online` : notre ping `up` OU UISP `active` — une antenne démontée ne répond plus, et la découverte la recréerait), client **bloqué** refusé **sans dérogation** (`client_blocked` : l'intention de coupure vit sur la ligne). MAC inconnue des deux côtés = 404, jamais un succès inventé. Contrat d'erreur stable (`error_code`, table `ERROR_CODES` de `antennas.py`). Doc : `docs/api-antennas.md` |
| POST | `/api/v1/antennas/replace` | **Ticketing** | **Remplace l'antenne d'un client** : body `crm_client_id` + `old_mac` + `new_mac` (+ `crm_service_id`, `force`). ⚠️ **RATTACHE D'ABORD, SUPPRIME ENSUITE** — l'inverse de la spec S-Ticketing, voulu : supprimer d'abord laisserait le client sans antenne si le rattachement échoue, sans rejeu possible. Le rattachement est **celui de `/uisp/assign`** (`assign_device_to_crm_client`, pose de clé SSH + attente, budget `CALL_BUDGET_S` compté depuis le début de l'appel via `started=`) ; nouvelle antenne pas encore déclarée ⇒ `pending_registration` + `retry_after_seconds`, **ancienne conservée**. La nouvelle reprend le **service CRM de l'ancienne** (pas de 409 `multiple_services` quand l'ancienne est dans UISP). ⚠️ L'ancienne doit **appartenir au client** (CRM de son site UISP, sinon `lrs.uisp_crm_client_id`) : autre propriétaire ⇒ `old_device_not_owned`, aucun ⇒ `old_device_owner_unknown`. Client **bloqué** ou **filtre de contenu** actif ⇒ refus sans dérogation (décision opérateur du 2026-10-26 : faire débloquer d'abord). `force` ne lève **que** `device_online`. **Rejouable** : ancienne déjà absente + nouvelle déjà chez ce client = succès. Suppression de l'ancienne échouée après rattachement ⇒ 502 `old_device_delete_failed` + `new_assigned: true`. Location nginx dédiée `^~ /api/v1/antennas/` (**120 s**, zone `ticketing` 60 r/min). Nouvelle antenne absente de notre base : rattachée dans UISP, la fiche arrive par la découverte radio ou le sync |
| GET | `/api/v1/client-signal/history` | **Signal** | **Courbes des 7 derniers jours d'un abonné par MAC** : `lr_latency_ms`, `link_potential_pct`, `total_capacity_mbps`, `dl_throughput_mbps`, points de 30 min `{t, avg, min, max}` + seuil effectif (même service et mêmes seuils que les graphes « Plus d'infos » de la fiche — `lr_metric_history_service`). ⚠️ **Endpoint SÉPARÉ de `/client-signal` exprès** : ici tout est lu en base (quelques ms), là on ouvre une session SSH (6-15 s) — un tiers qui ne veut que les graphes ne doit ni attendre le SSH ni charger la file SSH partagée avec nos sondes. Trous **non comblés**, les 4 courbes **toujours présentes** (vides si aucun relevé, ex. potentiel d'un M5). Même clé `CLIENT_SIGNAL_API_KEY` : **deuxième route voulue** du router `client_signal.py` (lecture de la qualité d'un lien, même pouvoir) — la liste des routes que cette clé ouvre est verrouillée par `_ROUTES_OPEN_TO_THE_KEY` dans `tests/test_client_signal_scoped_key.py`. Couverte par la location nginx `^~ /api/v1/client-signal` existante |

### Frontend Next.js
| Page | Chemin | Contenu |
|---|---|---|
| Devices | `/devices` | Liste avec statut, dernière vue, métriques, modal détail. Sur un **LR**, un **AF60** et un **switch** (courbe de son port fibre), la fiche expose un bouton **« Plus d'infos — graphes d'historique »** (`MetricHistoryModal`) : courbes SVG sur 24h/7j/30j ou une plage de dates, avec **onglets** pilotés par `available_metrics` (latence Internet, capacité du lien, potentiel du lien, capacités DL/UL, débits DL/UL, **occupation du lien** sur un AF60). Bande min/max (garde visible un pic court noyé par la moyenne du bucket), ligne de seuil (au-dessus ou en dessous selon `threshold_direction`), survol détaillé, chiffres clés, et la **cadence réelle** du relevé affichée (elle est dictée par la durée d'un tour de poll, pas par le graphe). **Les trous = périodes sans mesure**, pas des 0. Source : `/devices/{id}/metric-history` |
| Accès clients | `/access` | Table des LR abonnés (source UISP). Chaque ligne porte l'**id du client CRM** (`lrs.uisp_crm_client_id`, colonne « ID CRM ») **seulement s'il existe** — un équipement non rattaché dans UISP n'en affiche aucun ; la recherche accepte aussi cet id (égalité exacte, migration `g3b4c5d6e7f8`). ⚠️ Les **compteurs du parc** (total / actifs / bloqués / bridge, et les badges des onglets) sont soumis au droit `fai.stats` et **retirés de la réponse** quand il manque — `stats` vaut alors `null`, jamais des zéros. Le filtrage, la recherche et le tri restent entiers. Voir **Profils d'accès — qui voit quoi**. Filtres dont **« Hors supervision »** : LR sans IP **et** non vu par UISP depuis `OUT_OF_SUPERVISION_DAYS` — badge ambre, **exclu du compteur « Accès actif »** (la tuile indique combien sont exclus). Distinct de « Hors ligne > 1 mois » (`long_offline`, absence prolongée vue par UISP) : ici c'est une absence de **mesure**, pas une absence constatée |
| Point-à-Point | `/site-links` | Sous-page de **Liaisons** dans le menu (menu volant, avec « Liaisons clients » = `/lr-health`), même droit `lr_health.view`. Les backhauls P2P (AF60 / airMAX) sous leur plancher de capacité, **dessinés pylône ↔ pylône** : un F60 sur chaque pylône, le faisceau rouge sous le plancher (vert sinon), la capacité du bout le plus dégradé au centre, la mesure de chaque extrémité à l'extérieur de son pylône. Les deux bouts sont **appariés par le BACKEND depuis le câblage** (`site_links`, par MAC — la même source que `/topology`), plus d'après le nom (2026-09-22). Chaque bout porte la **raison** de son état (`measured` / `no_data` / `down` / `unknown` / `unsupervised` / `uncabled`), qui remplace l'ancien « extrémité non listée » recouvrant cinq cas. Seuls les bouts **en ligne ET mesurés** entrent dans le verdict, la liaison vaut le **pire** d'entre eux ; aucun bout mesuré ⇒ liaison **non évaluée** (nommée dans une liste dépliable), jamais « saine ». Une radio P2P absente du câblage n'est pas escamotée (autre bout `uncabled`). Plancher AF60 = **1950 Mb/s sur la MOYENNE** des deux sens depuis le 2026-09-22 (il était à 975) — l'alerte WhatsApp `af60_link_substandard` garde son propre réglage. Logique pure : `lr_health_service.build_site_link_pairs`, verrouillée par `tests/test_site_link_pairs.py` Était un onglet de `/lr-health` jusqu'au 2026-09-19. Source : `/lr-health/site-links` |
| Journal des coupures | `/downtime-log` | **L'historique daté des pannes** — « AT1 : tombé 16:04, revenu 18:12, 2h08 ». Sous **Supervision**, droit `uptime.view`. Fenêtre 24 h / 7 j / 30 j (défaut **7 j**) ou plage de dates ; la fenêtre d'un raccourci **glisse avec l'horloge** (battement 60 s), sinon une panne survenue après l'ouverture de l'onglet ne rentrerait jamais dans la borne haute. Une carte par **site**, la plus touchée d'abord, avec ses épisodes datés, le badge **instable · N cycles** sur un épisode fusionné et **toujours coupé** sur une panne en cours. ⚠️ **Une panne de site est une coupure de son SWITCH** — la règle de `fn_site_outage_summary` (migration `r6b7c8d9e0f1`), reprise telle quelle pour que la page et les graphes du tableau de bord ne puissent pas se contredire ; un site à deux switches vaut le **pire** des deux, jamais leur moyenne. ⚠️ **Les équipements NON-switch tombés sont REPLIÉS, jamais tus** : ils ne comptent pas dans les chiffres (qui restent ceux des switches) mais sont nommés sous le journal — les taire ferait lire « aucune panne » là où un secteur entier était mort, un négatif faux. ⚠️ **Aucun abonné (LR)** : voir l'endpoint. Source : `/network-uptime/downtime-log` |
| Anomalies détectées | `/incidents` | Anomalies actuellement détectées (lecture seule, résolution automatique) |
| _(bandeau, toutes pages)_ | `AlertBanner` dans `AppShell` | **Anomalies à acquitter à la main** — F60 dégradée / vitesse de port dégradée / équipement instable, dans l'en-tête collant, avec un bouton **Résoudre** par ligne. Ne rend **rien** quand il n'y a rien à acquitter. ⚠️ Une ligne peut désigner une anomalie **déjà rétablie** : elle atteste que c'est arrivé, `/incidents` dit ce qui se passe maintenant. Rafraîchi toutes les 30 s. Source : `/manual-alerts`. Voir **Bandeau d'anomalies à acquitter** |
| Capacité du réseau | `/capacity` | 2 cercles (LTU/airMAX) consommé vs disponible sur tout le réseau + barres par site (LTU/airMAX séparés) ; clic site → table Rockets (connectés/max + largeur). Donut SVG custom (pas de lib de charts). Inclut la section **« Capacité infra par site »** (table Site/Équip. infra/Max/Marge, marge +N vert / -N rouge) alimentée par la clé `infra` de `/network-capacity`. ⚠️ Les **deux cercles** disparaissent sans le droit `capacity.totals`, et « Capacité par site » perd ses **chiffres absolus** (« 39/120 ») en gardant ses **pourcentages** — barres en pleine largeur et non cliquables. « Rockets saturés » et le budget infra restent entiers. Voir **`capacity.totals`** |
| Consommation clients | `/clients` | Volumes consommés par abonné, repliés site → Rocket → client, sur 24 h / 7 j / 30 j / depuis toujours ou une plage de dates. ⚠️ Le **compteur « N clients »** du bandeau et la **colonne « Clients »** des tableaux sont soumis au droit `clients.count` et **retirés de la réponse** quand il manque — les deux ensemble, le compteur étant la SOMME des colonnes, calculée dans le navigateur. Les **volumes restent entiers** : le droit porte sur le nombre d'abonnés, pas sur leur trafic. Voir **`clients.count`** |
| Topologie du réseau | `/topology` | **Graphe inter-sites** — sites rendus par l'icône de pylône (`public/devices/antenne.png` ; ⚠️ **dans `devices/`** car le middleware d'auth intercepte tout sauf ce dossier — ailleurs l'image serait redirigée vers `/login`). **`refreshInterval` 60 s** depuis le 2026-08-17 (elle n'en avait délibérément pas tant qu'elle n'affichait que du câblage — les **Routes vers Internet** y ont mis de la charge live, sur laquelle on décide ; 60 s = la cadence du poll AF60, pas plus vite). Affiche la date du dernier rapatriement du câblage, distincte de l'état des équipements qui est de maintenant. **Écran dépouillé** : le graphe seul (ni tuiles, ni légende, ni liste des liaisons — le détail d'un lien est au survol). **Pleine largeur** (`FULL_WIDTH_ROUTES` dans `AppShell` : la colonne perd son `max-w-6xl`). Le menu ne s'y replie plus depuis le 2026-09-19 : c'est désormais une **barre d'icônes de 76 px** (style UISP, cf. `Sidebar`), qui ne prend presque rien au graphe. Sous chaque site, le compteur **« 14/1 »** (équipements d'infra / en panne, la part rouge) et, si une de ses liaisons est pleine, un **anneau violet** autour de son icône + le pourcentage d'occupation (cf. **Le SITE saturé sur `/topology`** — canal visuel séparé, la saturation étant orthogonale à la panne). ⚠️ **Aucun bloc d'anomalies sous la carte** : sites sans liaison, composantes séparées et extrémités non supervisées restent **exacts dans la réponse d'API** (`layout.orphan_sites`, `layout.components`, `stats.unsupervised_ends`) et **visibles sur le dessin** (un site orphelin y est dessiné, simplement flottant) ; `scripts/dump_site_topology.py` continue de les nommer en clair. Rendu SVG **en couches** (jamais en arbre — le graphe porte de vraies boucles), nœuds cliquables pour filtrer les liaisons d'un site, liaisons colorées par **notre** mesure (vert au-dessus du plancher / ambre dégradée / rouge hors service / **gris non mesurée**), boucles de redondance en pointillé. Sous le graphe : la liste des liaisons avec leurs liens physiques et l'état de chaque bout, puis la section **« Ce que la carte ne montre pas »** (sites sans liaison, composantes séparées, liaisons sans mesure, extrémités non supervisées). Complète `SiteTopology` (intra-site, sur `/sites`). **Bascule Graphe / Carte** dans l'en-tête → voir **Vue carte de la topologie**. Bouton **« Carte Word »** dans le même en-tête : télécharge la cartographie imprimable (`/network-topology/export/word`). Passe par `fetch` + blob et **pas** un `<a download>` nu — la composition prend une seconde ou deux côté serveur, et un échec s'ouvrirait en JSON brut dans un onglet au lieu de s'afficher dans l'en-tête. **Panneau latéral `TopologyRoutesPanel`** à la sélection d'un site : **toutes** ses sorties vers Internet (repliées au-delà de 3, jamais filtrées), la meilleure en tête, chaque saut en **jauge `porté / plafond`** et le **point de saturation** — celui où il RESTE le moins, pas le plus rempli. Dit d'abord la NATURE du site : « point de décision » (plusieurs sorties) ou « site enfant » avec renvoi vers son décideur. Cliquer une route la **surligne** (le graphe estompe le reste, la carte filtre — `highlightPairs`/`highlightSites`, les deux vues ne peuvent pas se contredire). ⚠️ Une route non mesurée n'affiche **aucune barre** et jamais « 0 % ». Voir **Routes vers Internet**. Source : `/network-topology` |
| Destinations Internet | `/traffic` | 3 sections : **Débit en direct** (descendant/montant Gb/s + partage par opérateur, `/traffic/throughput`, refresh 30 s), **Débit descendant par opérateur** (graphe d'aires empilées SVG sur 1h/6h/24h, `/traffic/throughput-history`) et **Volume** (par opérateur sur 24h/7j/30j, down/up/total + part, `/traffic/top-destinations`). Repère les candidats à un serveur de cache. **Vide tant que `NETFLOW_COLLECTOR_ENABLED=false` ou que le routeur n'exporte pas vers le collecteur** |
| Règles du routeur | `/router-rules` | Sous **FAI** dans la barre latérale (à côté des Activités du système, ex-« Journal des blocages »). Les coupures d'abonnés **réellement posées sur le routeur de cœur**, lues en direct à l'ouverture. Complète les deux autres vues du blocage : le **journal** dit ce qui s'est passé, la **base** ce qu'on croit avoir posé, celle-ci ce que le routeur porte **maintenant** — la seule qui réponde à « ce client a payé, pourquoi est-il coupé ? ». Tuiles (règles, coupés à tort, MAC inconnues, coupures manquantes, posées par nous), bloc rouge des **coupures absentes du routeur**, table filtrable (client/MAC/site/état/origine/trafic jeté/commentaire). ⚠️ **Pas de `refreshInterval`** (⚠️ `/topology` en a repris un depuis : ici la raison est plus forte) : chaque chargement ouvre une session API RouterOS — le clic dans le menu **est** la demande, et le bouton « Actualiser » rejoue la lecture. Une règle **désactivée** est listée mais marquée « ne coupe pas » (elle explique un client bloqué toujours en ligne). Source : `/router-rules` |
| Demandes de coupure | `/fai-requests` | Sous **FAI**. Les demandes reçues du système de paiement (**toutes les origines** par défaut depuis le 2026-09-19, `Block_all.php` n'est plus qu'un filtre), **une ligne par demande**, avec l'état RÉEL du client aujourd'hui : coupé / **NON COUPÉ ⚠** / rétabli / fiche supprimée, et **par quel mécanisme** (son LR ou le repli routeur). Filtres origine + **plage de dates** + recherche. ⚠️ Les colonnes du journal sont figées à l'instant de l'action, la colonne « Maintenant » est relue en base à chaque affichage — c'est leur **désaccord** qui est l'information. Bandeau rouge dès qu'un client sous ordre de coupure est toujours en ligne. Source : `/fai-journal` (clé `current`). Voir **Demandes de coupure** |
| Message aux clients | `/broadcast` | Sous **FAI**. Choisir les destinataires (actifs / bloqués / hors supervision / tous), voir **avant** d'envoyer combien de numéros recevront le message et quels clients n'ont pas de numéro dans leur nom, écrire le message (français, arabe, emojis), confirmer. L'envoi se poursuit côté serveur même onglet fermé ; la page en suit l'avancement (envoyés / échecs / en attente, temps restant, rafraîchi toutes les 5 s pendant un envoi), permet de l'**arrêter** et, à la fin, de **renvoyer aux seuls échecs**. Historique des envois (date, auteur, catégories, résultat). Droits : `broadcast.view` (voir) et `broadcast.send` (rédiger, envoyer, arrêter, relancer) — cocher **les deux** sur un profil qui envoie. Source : `/client-broadcasts` |
| Diagnostics d'accès | `/access-diagnostics` | 2 sections d'anomalies de gestion du parc abonné (sidebar **Anomalies**) : **LR qui refusent le SSH** (mot de passe invalide / SSH désactivé / clé d'hôte incompatible — les **offline sont exclus**, ce n'est pas un refus) et **découverts par radio mais absents de UISP** (non provisionnés, potentiellement non facturés). Source : `/access-diagnostics`. La 1re remplace côté UI l'ancien diag SSH par grep de logs. La 2e porte l'**action d'enrôlement** : bouton par ligne + « Tout enrôler dans UISP », avec un interrupteur **Forcer** décoché par défaut (il écrase une clé existante — cf. **Enrôlement UISP**). Une ligne déjà enrôlée affiche la date au lieu du bouton : elle attend le sync quotidien |
| Profils et accès | `/admin` | **Section Administration** (sidebar **Administration**, visible avec `admin.access`). Deux onglets : **Profils** — le catalogue complet du système à cocher, en deux blocs par groupe (**Interfaces visibles** / **Actions autorisées**), parce qu'un agent peut voir la page FAI sans pouvoir couper un abonné ; **Utilisateurs** — créer un compte, l'affecter à un profil, réinitialiser son mot de passe, l'activer/désactiver. ⚠️ Le formulaire est construit **entièrement** depuis `/access-control/permissions` : aucune fonctionnalité n'y est écrite en dur, donc l'écran ne peut pas oublier une nouveauté. Le profil **Administrateur** y apparaît en lecture seule (verrouillé). Voir **Profils d'accès — qui voit quoi**

### À implémenter (prochaines phases)
- [ ] Tests unitaires et d'intégration
- [ ] Config nginx pour la production (reverse proxy)

## Déploiement production (serveur physique)

Le système est prévu pour être déployé sur un serveur physique après validation maquette.

### Points d'attention pour la production
- Mettre `APP_ENV=production` dans le `.env` du serveur → uvicorn sans `--reload`, avec workers
- **Scheduler isolé en prod** : `docker-compose.prod.yml` ajoute des containers dédiés (`RUN_MODE=scheduler`, `SCHEDULER_ENABLED=true`) qui exécutent APScheduler en process séparés, un par `SCHEDULER_GROUP` : **`scheduler`** (`fast` — disponibilité de l'INFRA + maintenance), **`scheduler-heavy`** (`heavy` — SSH : sonde LR, blocage + snmp/power/uisp_sync/switch_port), **`scheduler-ping-lr`** (`ping-lr` — le ping des LR clients, SEUL), et **un container par poll fan-out** : **`scheduler-poll-switch`** (`poll-switch` — le SNMP des switches, isolé depuis le 2026-08-11 : servis en dernier derrière ~100 radios, ils ont passé 14 h sans écriture, rendant `switch_port_down`/`fiber_link_down` aveugles), **`scheduler-poll-af60`** (`poll-af60`), **`scheduler-poll-ltu`** (`poll-ltu`), **`scheduler-poll-airos`** (`poll-airos`). Le `backend` tourne avec `SCHEDULER_ENABLED=false` et peut scaler à `UVICORN_WORKERS>1` sans dupliquer les jobs (sinon chaque worker démarrerait son propre scheduler → SSH/alertes en double). Les migrations Alembic restent gérées par le container `backend` ; les schedulers attendent `backend: service_healthy` avant de démarrer. **Le découpage des groupes est dans `jobs.py` (`_JOBS_BY_GROUP`)** : un job non classé est conservé en `fast` (jamais perdu silencieusement). **`ping-lr` est séparé de `fast`** parce que le sweep LR (~600 hôtes) lance des centaines de sous-process `ping` à la re-confirmation quand beaucoup de LR sont down côté abonné (normal) : dans le même process, cette rafale disputait le CPU au sweep infra, seule source d'incidents. **Les 3 polls HTTP (ltu/airos/af60) ont été SORTIS de `heavy` en process séparés (2026-08-03)** : leurs fetches HTTP async y étaient affamés par les threads SSH (`lr_internet_probe`, paramiko tient le GIL pendant sa crypto), et la phase 2 de ltu/airos (persistance de CENTAINES de LR en série, tours de 7-22 min mesurés) affamait AF60 dont le travail est minuscule → sa courbe débit/capacité n'avait qu'un point toutes les ~3 min. Un process par job = aucune famine croisée : **AF60 seul tombe à quelques secondes/tour (1 pt/min)** ; ltu/airos restent lents par leur propre phase 2 (à optimiser séparément) mais ne ralentissent plus personne.
- **Collecteur NetFlow isolé** : un container dédié `netflow-collector` (`RUN_MODE=collector`, entrée `app/tasks/collector_runner.py`) écoute le NetFlow exporté par le MikroTik (UDP) — un listener permanent, pas un job APScheduler. Off par défaut (`NETFLOW_COLLECTOR_ENABLED=false` → idle). Le port UDP n'est publié que sur l'IP LAN via `docker-compose.lan.yml` (`${LAN_BIND_IP}:2055/udp`), **jamais 0.0.0.0** ; **verrouiller la source au MikroTik au firewall** (NetFlow non authentifié). Déposer `backend/data/GeoLite2-ASN.mmdb` (cf. `backend/data/README.md`) pour les noms d'opérateurs.
- Séparer les volumes Docker pour les données PostgreSQL sur un stockage persistant.
- **Postgres réglé pour le serveur** (2026-09-15, `docker-compose.prod.yml`, service `postgres`) : `shared_buffers=8GB`, `effective_cache_size=20GB`, `maintenance_work_mem=1GB`, `work_mem=32MB`, `shm_size: 1g`. Il tournait sur les valeurs par défaut de l’image (128 Mo de cache sur 31 Go) : 52 % de lectures servies par le cache Postgres et 8,7 M pages écrites par les requêtes elles-mêmes (`scripts/diag-perf.sh`, 2026-09-11). ⚠️ **Prod seulement** (tailles calées sur 31 Go). ⚠️ Changer ce bloc exige de **recréer** le conteneur (`dc up -d postgres`) : un `restart` relance l’ancienne commande.
- **`pg_stat_statements` chargé** (2026-09-15) : `shared_preload_libraries` dans `docker-compose.prod.yml` + extension créée par la migration `d9e8f7a6b5c4`. ⚠️ Création **conditionnelle** (extension disponible ET rôle superutilisateur), jamais bloquante : un outil de diagnostic ne doit pas pouvoir empêcher l'API de démarrer. Sans le préchargement, la vue existe mais ne mesure rien. Lue par la section Postgres de `scripts/diag-perf.sh`.
- **Durée de chaque requête dans le log nginx** (2026-09-15) : `rt=$request_time urt=$upstream_response_time`, ajoutés **en fin** du `log_format main` pour qu'un lecteur existant garde ses champs à la même place. Classement des appels les plus lents (temps cumulé, identifiants ramenés à `{id}`) : section 5 de `scripts/diag-perf.sh`. ⚠️ `nginx.conf` est monté **fichier par fichier** : après un `git pull`, un `nginx -s reload` relit l'ANCIEN contenu (le montage pointe l'inode d'origine) → `dc restart nginx`.
- **`Upgrade` relayé au frontend pour un WebSocket SEULEMENT** (2026-09-15, `map $http_upgrade $ws_upgrade / $ws_connection` dans `nginx.conf`). `location /` posait `Connection: upgrade` sur **toutes** les requêtes et relayait l’`Upgrade` du client tel quel : un client HTTP/1.1 qui propose `Upgrade: h2c` (outils de surveillance) restait suspendu jusqu’au timeout — **30 s contre 0,03 s** sans l’en-tête. Révélé par le nouveau `rt=` : 233 « GET // » par heure depuis 10.135.1.100 et 10.135.15.5, tous en 499 après ~20 s, donc des sondes qui voyaient le superviseur **en panne** alors qu’un navigateur (HTTP/2) n’avait aucun souci. Verrouillé par `tests/test_nginx_upgrade_relay.py`.
- **Ressources du serveur utilisées** (2026-09-17, `docker-compose.prod.yml`) : `UVICORN_WORKERS` **4** (défaut prod, 2 avant), `POLL_PERSIST_CONCURRENCY` **16** sur `poll-ltu`/`poll-airos` (8 avant — possible parce que la file est entrelacée par Rocket), `max_connections` **200**, limites mémoire relevées (backend et heavy 1,5 Go, ltu/airos/netflow 1 Go, switch/af60 512 Mo). ⚠️ **Chaque process Python a SON réservoir de connexions** (`DB_POOL_SIZE` + `DB_MAX_OVERFLOW`, et l’API un par worker) : le total au pire (**172**) doit tenir sous `max_connections` moins la réserve — `tests/test_db_connection_budget.py` échoue si on relève un réservoir, un nombre de workers ou une parallélisation sans relever le plafond. Petits consommateurs (ping-lr, switch, af60, netflow) à 3 + 5. ⚠️ Les tâches de phase 2 tiennent une connexion chacune : la parallélisation d’un poll ne doit jamais dépasser son réservoir (sinon elles attendent le réservoir au lieu du verrou). ⚠️ Là où le goulot est la RADIO (SSH, ICMP), ne **pas** paralléliser davantage : au-delà d’environ 150 poignées de main simultanées les LR décrochent.
- Mettre en place un reverse proxy (nginx ou Caddy) devant uvicorn.
- Remplacer les mots de passe et l'`API_KEY` par des valeurs fortes dans `.env`.
- Logs : rediriger stdout vers un aggregateur (Loki, ELK, ou simple fichier rotatif).
- **Auth UI** : le dashboard est protégé par login + sessions serveur (`auth_service.py`, cookie `supervisor_session` HttpOnly+Secure+SameSite=Lax, toutes les routes derrière `require_user_or_api_key`), et chaque route porte en plus son **contrôle de droits par profil** (`require_permission` — voir **Profils d'accès — qui voit quoi**). Créer le premier compte admin après le 1er déploiement : `LAN_BIND_IP=10.135.3.25 docker compose -f docker-compose.yml -f docker-compose.prod.yml -f docker-compose.lan.yml exec backend python scripts/create_admin.py` (cf. **Commandes de déploiement type** — toujours les 3 `-f` + `LAN_BIND_IP`).
- **Exposition réseau** : nginx est bindé `127.0.0.1` uniquement → l'IP publique reste accessible **seulement par tunnel SSH** (`ssh -L 8443:127.0.0.1:443 a2@<serveur>` → `https://localhost:8443/`). Pour un **accès LAN direct** (réseau interne d'entreprise, pas de tunnel), composer en plus `docker-compose.lan.yml` avec `LAN_BIND_IP` = l'IP LAN du serveur : nginx ajoute alors un binding sur cette IP **seulement** (jamais `0.0.0.0`), donc l'interface publique reste non-exposée. L'accès LAN se fait en HTTPS (`https://<LAN_BIND_IP>/`, avertissement de certificat à accepter une fois). **Ne jamais binder `0.0.0.0`** (incident 2026-05-17).

### Commandes de déploiement type

> **Serveur de prod = `10.135.3.25` (sur le LAN, derrière le FortiGate 40F).**
> Le déploiement STANDARD compose **3 fichiers** (`docker-compose.yml` +
> `.prod.yml` + `.lan.yml`) avec **`LAN_BIND_IP=10.135.3.25`** — c'est ce qui
> donne l'accès LAN direct `https://10.135.3.25/` (l'IP publique reste
> tunnel-only). `docker-compose.lan.yml` impose `LAN_BIND_IP` (`:?`) : sans lui
> le `up` échoue. ⚠️ **TOUTE** commande `docker compose` sur cette stack (`up`,
> `logs`, `exec`, `restart`, `down`…) doit reprendre les **3 `-f` + `LAN_BIND_IP`**,
> sinon le binding LAN saute. Astuce : `export LAN_BIND_IP=10.135.3.25` puis un
> alias `dc='docker compose -f docker-compose.yml -f docker-compose.prod.yml -f docker-compose.lan.yml'`.

```bash
# Sur le serveur (10.135.3.25)
git pull
cp .env.example .env  # 1re fois seulement, puis éditer (APP_ENV=production, secrets…)

export LAN_BIND_IP=10.135.3.25
alias dc='docker compose -f docker-compose.yml -f docker-compose.prod.yml -f docker-compose.lan.yml'

# Déploiement standard (11 conteneurs : postgres + backend + frontend +
# scheduler[fast] + scheduler-heavy + scheduler-ping-lr + scheduler-poll-af60 +
# scheduler-poll-ltu + scheduler-poll-airos + scheduler-poll-switch + netflow-collector). Le backend
# (RUN_MODE=api) applique les migrations Alembic au démarrage.
dc up -d --build
dc logs -f backend            # suivre les migrations + le démarrage

# Créer le premier compte admin (une fois)
dc exec backend python scripts/create_admin.py
```

## Commandes utiles

```bash
# Démarrer l'environnement local
docker compose up --build

# Vérifier la santé de l'API
curl http://localhost:8000/api/v1/health

# Ajouter un équipement à superviser (avec API key)
curl -X POST http://localhost:8000/api/v1/devices \
  -H "Content-Type: application/json" \
  -H "X-API-Key: <votre_api_key>" \
  -d '{"name":"LTU Rocket","ip_address":"192.168.1.10","device_type":"ltu_rocket"}'

# Suivre les logs en temps réel
docker compose logs -f backend

# Créer une migration après changement de modèle
docker compose exec backend alembic revision --autogenerate -m "description"

# Appliquer les migrations manuellement
docker compose exec backend alembic upgrade head

# Linter
docker compose exec backend ruff check app/
docker compose exec backend ruff format app/
```
