import logging
from functools import lru_cache

from pydantic import computed_field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger(__name__)

# Content-block categories → human label, in UI display order. The domain set
# for each key lives in Settings.content_block_domains_<key> (env-overridable).
CONTENT_BLOCK_LABELS: dict[str, str] = {
    "facebook": "Facebook / Instagram",
    "whatsapp": "WhatsApp",
    "tiktok": "TikTok",
    "snapchat": "Snapchat",
    "youtube": "YouTube",
    "telegram": "Telegram",
}

# One-line "what this actually covers", shown under each label in the UI. The
# operator cannot be expected to know that blocking YouTube leaves Google search
# standing — so each caveat is stated where it is acted upon rather than left in
# the docs.
CONTENT_BLOCK_DESCRIPTIONS: dict[str, str] = {
    "facebook": "Facebook, Instagram, Messenger, Threads",
    "whatsapp": "Messages, appels et médias WhatsApp",
    "tiktok": "TikTok : appli, web, CDN vidéo et télémétrie ByteDance",
    "snapchat": "Snapchat : appli, web, CDN médias et Snap Kit",
    "youtube": "Vidéos, applis mobile et Kids, lecteurs embarqués — la recherche Google reste accessible",
    "telegram": "Telegram (messages et médias)",
}

# ---------------------------------------------------------------------------
# Contenu adulte (18+) — une PSEUDO-plateforme, délibérément hors du catalogue
# ci-dessus.
#
# Le catalogue est « clé → liste de domaines » (cf. content_block_catalog) ; le
# 18+ n'en a pas et ne peut pas en avoir : « tous les sites adultes » se compte
# en millions de domaines, intenable sur une petite radio. On délègue donc la
# catégorisation à un résolveur familial en amont du dnsmasq du LR
# (`content_block_family_resolvers`, Cloudflare for Families par défaut), et
# l'état vit dans la colonne booléenne `lrs.block_adult_content` — jamais dans
# `blocked_categories`.
#
# ⚠️ NE PAS l'ajouter à CONTENT_BLOCK_LABELS pour « simplifier » : ce dict pilote
# content_block_catalog(), qui ferait un getattr sur un `content_block_domains_adult`
# inexistant — et, s'il existait vide, l'API répondrait 200 « filtre appliqué »
# en n'ayant rien bloqué du tout.
ADULT_CONTENT_KEY = "adult"
ADULT_CONTENT_LABEL = "Contenu adulte (18+)"
ADULT_CONTENT_DESCRIPTION = (
    "Sites pour adultes, catégorisés en continu par un résolveur DNS familial "
    "en amont (pas une liste de domaines figée)"
)


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
    )

    # Application
    app_name: str = "network-supervisor"
    debug: bool = False
    log_level: str = "INFO"
    app_env: str = "development"  # development | production

    # API Key — set a strong secret in production; leave empty to disable auth
    api_key: str = ""

    # Dedicated key for the external payment system. Accepted ONLY on the /fai
    # routes (block / unblock / status), never on the rest of the API — so it can
    # be handed out and rotated without touching `api_key` (dashboard + scripts).
    # Empty = no dedicated key; /fai then only accepts api_key or a session.
    fai_api_key: str = ""

    # Clé dédiée à la SEULE route GET /fai/verify (contrôle pré-vol d'un LR),
    # tenue par le système tiers qui interroge l'état des LR. Scellée à cette
    # route : elle n'ouvre ni block/unblock/status (clé `fai_api_key`) ni le
    # reste de l'API (`api_key`), et se distribue / rotationne indépendamment.
    # Vide = pas de clé dédiée ; /fai/verify retombe alors sur l'auth /fai
    # (clé paiement, master api_key ou session).
    lr_verify_api_key: str = ""

    # Clé dédiée à la SEULE route POST /uisp/assign (association équipement ↔
    # client CRM), tenue par le système de paiement qui adopte les équipements
    # nouvellement installés. Scellée à cette route : elle n'ouvre ni /uisp/sync
    # (qui réécrit l'inventaire), ni block/unblock, ni le reste de l'API.
    #
    # ⚠️ Elle existe parce que `/uisp/assign` est atteignable sur la VIP publique
    # .229, laquelle sert l'API ENTIÈRE (contrairement au listener .233 qui ne
    # sert que /fai). Sans clé cloisonnée, faire consommer cette route par un
    # tiers oblige à lui confier `api_key` — c.-à-d. `DELETE /devices/{id}` et
    # `/uisp/sync` par la même occasion. C'est la situation constatée le
    # 2026-08-11, à l'origine de cette clé.
    #
    # Vide = pas de clé dédiée ; /uisp/assign retombe alors sur l'auth normale
    # (master api_key ou session), donc sur exactement ce qu'on veut éviter.
    uisp_assign_api_key: str = ""

    # Clé dédiée aux SEULES routes /content-filter (filtre de contenu par
    # plateforme, indexé par MAC), tenue par le système tiers qui pilote les
    # options de filtrage vendues à l'abonné. Scellée à ces routes : elle
    # n'ouvre ni /fai/block (couper l'accès entier d'un abonné est un autre
    # pouvoir), ni /devices, ni le reste de l'API.
    #
    # Vide = pas de clé dédiée ; /content-filter retombe alors sur l'auth
    # normale (master api_key ou session), donc sur exactement ce qu'on évite
    # en confiant une clé à un tiers.
    content_block_api_key: str = ""

    # Clé dédiée à la SEULE route GET /client-signal (qualité du signal et de la
    # latence d'un abonné, par MAC de son LR), tenue par le système tiers qui
    # interroge la qualité de service d'un client. Scellée à cette route : elle
    # n'ouvre ni /devices (donc pas `DELETE /devices/{id}`), ni /uisp/sync, ni
    # block/unblock — LIRE la qualité d'un lien et AGIR sur l'abonné sont deux
    # pouvoirs distincts, et c'est tout l'objet du cloisonnement.
    #
    # ⚠️ Elle n'a délibérément aucun repli sur `fai_api_key` ni sur
    # `content_block_api_key` : le consommateur de la qualité de service est un
    # système différent de celui qui coupe et de celui qui filtre. Le repli est
    # sur l'auth normale seulement, pour que le dashboard et les scripts
    # d'exploitation continuent de passer.
    #
    # Vide = pas de clé dédiée ; /client-signal retombe alors sur l'auth normale
    # (master api_key ou session) — c.-à-d. confier la clé maîtresse au tiers,
    # exactement ce qu'on veut éviter.
    client_signal_api_key: str = ""

    # Clé dédiée à la SEULE route GET /site-status (état up/down de chaque site),
    # tenue par un système tiers. Même raison d'être que `client_signal_api_key` :
    # la route est servie sur la VIP .229 qui fronte l'API ENTIÈRE, donc sans clé
    # dédiée il faudrait confier `api_key` au tiers. Aucun repli sur les autres
    # clés cloisonnées ; repli sur l'auth normale seulement (session / maîtresse).
    # Vide = pas de clé dédiée.
    site_status_api_key: str = ""

    # Clé dédiée aux SEULES routes /antennas (suppression / remplacement d'une
    # antenne abonnée), tenue par S-Ticketing. Ces routes ÉCRIVENT dans UISP et
    # SUPPRIMENT des lignes de notre base : un pouvoir distinct de tous les
    # autres, d'où aucun repli sur une autre clé cloisonnée — repli sur l'auth
    # normale seulement (session / maîtresse). Vide = pas de clé dédiée.
    ticketing_api_key: str = ""

    # Journal d'audit des blocages / déblocages (une ligne par action). Fichier
    # texte, dans un volume bind-monté → survit aux redéploiements.
    fai_log_path: str = "/app/logs/fai_actions.log"

    # Preuves d'exécution attachées aux entrées du journal : un fichier texte par
    # action (la transcription de la session SSH). Séparé du journal parce qu'une
    # entrée du journal est UNE ligne — une sortie multi-lignes n'y tient pas.
    fai_evidence_dir: str = "/app/logs/fai_evidence"

    # Mot de passe SSH « standard » attendu sur un LR gérable, contrôlé par la
    # route GET /fai/verify (le système de paiement vérifie qu'un LR est prêt à
    # être piloté). Le check est en base : le `ssh_password` stocké sur la fiche
    # doit valoir cette valeur ET la dernière sonde doit avoir authentifié
    # (ssh_status=ok) — l'auto-réparation du fallback promeut sur la fiche le mot
    # de passe qui marche, donc `ssh_password == attendu` + `ssh_status==ok`
    # prouve que c'est bien ce mot de passe qui ouvre la session.
    fai_expected_lr_ssh_password: str = "A2HQ@87654321"

    # ── Repli MikroTik ──────────────────────────────────────────────────────
    # Filet de sécurité du blocage client : quand la coupure sur le LR n'aboutit
    # pas (LR éteint, SSH refusé, mot de passe rejeté), on pose une règle drop sur
    # le routeur de cœur, qui coupe sans dépendre de l'équipement du client.
    # Voir `mikrotik_service` et `client_block_service._reconcile_router`.
    # Off par défaut : sans mot de passe le repli reste inactif et le système se
    # comporte exactement comme avant.
    mikrotik_enabled: bool = False
    mikrotik_host: str = "10.135.0.1"     # IP LAN du routeur (celle du NetFlow)
    mikrotik_port: int = 8728             # API RouterOS binaire
    mikrotik_user: str = "Suspension"     # compte dédié aux opérations firewall
    mikrotik_password: str = ""
    mikrotik_timeout: float = 15.0

    # CORS — comma-separated origins. Leave empty to disable cross-origin sharing.
    cors_origins: str = "http://localhost:3000"

    # PostgreSQL
    # ⚠️ Le POINT FINAL est voulu (2026-12-21) : « nom complet, n'ajoute aucun
    # suffixe ». Sans lui, glibc essaie aussi `postgres.<domaine de recherche>`,
    # que le DNS interne de Docker transmet au DNS de l'hôte — et un DNS externe
    # en panne (192.168.0.33 sur eno3) coupait le système de sa propre base.
    postgres_host: str = "postgres."
    postgres_port: int = 5432
    postgres_user: str = "supervisor"
    postgres_password: str = "supervisor_dev_password"
    postgres_db: str = "network_supervisor"

    # SQLAlchemy connection pool — tune for expected concurrency
    db_pool_size: int = 5       # persistent connections kept open
    db_max_overflow: int = 10   # extra connections allowed above pool_size

    # Scheduler
    scheduler_enabled: bool = True
    # Groupe de jobs enregistré par ce process scheduler. Permet d'isoler la
    # charge SSH/poll lourde du heartbeat de disponibilité (device_ping) sur des
    # PROCESS séparés (un seul GIL/event-loop par process). À ~1000+ devices, la
    # sonde SSH (ThreadPoolExecutor) saturait le GIL et affamait le device_ping
    # → last_seen figé pendant ~20 min. Voir register_jobs().
    #   - "all"     : tous les jobs (dev, process unique — défaut, comportement legacy)
    #   - "fast"    : disponibilité de l'INFRA + maintenance, tout async léger
    #                 (infra_ping, digest, flap, latency-aggregate, matviews,
    #                 rétention, rapports)
    #   - "heavy"   : SSH + gros fan-outs API (lr_probe, lr_plan, client_block,
    #                 snmp, ltu, airos, af60, power, uisp_sync)
    #   - "ping-lr" : le ping des LR clients, SEUL. Isolé de "fast" pour que sa
    #                 rafale de re-confirmation (des centaines de `ping` quand
    #                 beaucoup de LR sont down côté abonné) ne dispute jamais le
    #                 CPU au sweep infra, qui est la seule source d'incidents.
    scheduler_group: str = "all"

    # Polling intervals (seconds)
    ping_interval_seconds: int = 30
    # Intervalle du ping des LR CLIENTS (sweep séparé de l'infra). Plus lent que
    # l'infra : un LR down ne crée aucun incident (panne côté abonné), inutile de
    # le sonder aussi souvent — ça allège fping et le médium radio.
    client_ping_interval_seconds: int = 60
    snmp_interval_seconds: int = 60
    # Intervalle du poll SNMP des SWITCHES, séparé de celui des radios.
    # Le parc n'en compte qu'une quinzaine et leur collecte tient en quelques
    # secondes, alors qu'ils portent les alertes de port (switch_port_down,
    # switch_port_speed_low, fiber_link_down). Les servir à leur propre rythme
    # évite qu'ils attendent — ou perdent — le tour des ~100 radios.
    switch_snmp_interval_seconds: int = 60
    power_interval_seconds: int = 30

    # Warning digest — interval (minutes) between batched warning notifications
    warning_digest_minutes: int = 15

    # Anti-flapping — nombre de pings ratés consécutifs avant d'ouvrir un incident
    ping_down_threshold: int = 3

    # Concurrence de l'airos_api_poll_job (fetch status.cgi des LiteBeam airMAX).
    # Le fetch HTTP (login + status.cgi) est I/O-bound → on parallélise fort. À
    # ~290 devices, une concurrence de 12 étalait la Phase 1 sur ~4 min et le job
    # débordait son intervalle (3 min) → cascade de "maximum instances reached"
    # sur TOUS les jobs heavy. 50 ramène la Phase 1 à ~20-40 s. Combiné à la
    # deadline globale (_AIROS_POLL_DEADLINE_S), le job ne déborde plus jamais.
    airos_concurrency: int = 50

    # Concurrence de la PHASE 2 (persist + alert engine) des polls ltu/airos.
    # La phase 2 était SÉRIELLE : à ~800 LR, chaque LR fait ~14 allers-retours DB
    # (inject deltas + open-incidents + par règle : get_or_create AlertState +
    # increment/reset), soit ~11 000 requêtes en série → tours de 7-22 min. Les
    # LR sont des lignes DISJOINTES (métriques/AlertState/incidents propres) : on
    # les traite concurremment, chacun dans SA session, sous le verrou advisory du
    # ROCKET PARENT (sérialise 2 LR d'un même Rocket + évite le deadlock avec
    # snmp_poll — cf. persist_device_metrics). Borné pour ne pas épuiser le pool
    # DB (chaque tâche = 1 connexion). LTU garde sa DÉCOUVERTE (reconcile_peers)
    # sérielle : elle réattribue des LR par MAC et 2 Rockets en parallèle
    # pourraient courser sur un LR qui roame.
    poll_persist_concurrency: int = 8

    # Concurrence du snmp_poll_job. Le job était série (un walk SNMP à la fois)
    # → à 78 rockets/switches, aggravé par les timeouts des airMAX SNMP-off qui
    # s'additionnaient, un tour dépassait 60 s. Les collecteurs pysnmp sont async
    # → gather + sémaphore : les timeouts s'exécutent en parallèle.
    snmp_concurrency: int = 30

    # Concurrence du power_poll_job (REST API des UISP Power). Le job était série
    # → avec beaucoup de UISP Power (ou des injoignables qui timeout), un tour
    # dépassait l'intervalle de 30 s → APScheduler skippait chaque cycle. Fetch
    # HTTP async → gather + sémaphore, sous deadline globale (_POWER_POLL_DEADLINE_S).
    power_concurrency: int = 20

    # Concurrence de la sonde transit/latence LR (lr_internet_probe_job). Le job
    # était SÉRIE (une session SSH à la fois) → ~1 h par tour à 500 LR (chaque LR
    # n'était sondé qu'une fois/heure). On parallélise sur un pool de threads
    # dédié de cette taille (chaque sonde = paramiko sync borné par ses timeouts).
    # ARBITRAGE : trop bas → le tour déborde l'intervalle (« skipped: maximum
    # instances ») ; trop haut → N poignées SSH simultanées saturent le médium
    # radio partagé → pertes pendant le kex → « No existing session » sur des LR
    # pourtant sains (mesuré 2026-06-16 : ces LR se connectent en < 1,5 s en solo,
    # échouent à 150 en parallèle). Le backoff par LR (jobs.py) retire les LR
    # chroniquement KO du lot, ce qui permet de tenir une concurrence MODÉRÉE
    # sans déborder. ~80 est un bon point de départ ; ajuster en surveillant à la
    # fois les « skipped » (§ trop bas) et les « No existing session » (trop haut).
    lr_probe_concurrency: int = 80

    # Concurrence max du device_ping_job. Le job lançait TOUS les pings d'un coup
    # (asyncio.gather sur tout le parc) — à 600+ devices ça spawn 600 sous-process
    # `ping` simultanés qui se starvent mutuellement → des devices joignables
    # échouent en masse (faux "down") et le cycle déborde son intervalle de 30 s.
    # On borne le nombre de pings en vol via un sémaphore. ceil(parc/concurrence)
    # batchs × ~2 s/ping doit tenir sous ping_interval_seconds (ex. 600/100 ≈ 12 s).
    ping_concurrency: int = 100

    # Ping INFRA (Rockets base / switches / UISP Power / AF60) — équipements
    # critiques et PEU nombreux, pingés dans un sweep `fping` SÉPARÉ des ~600 LR
    # clients. Pourquoi séparer : un seul fping sur tout le parc (`-r 1 -t 800
    # -i 1`) envoyait ~680 paquets en ~0,7 s ; ce burst noyait l'ICMP que le CPU
    # de management des Rockets rate-limite → 2 sondes perdues → Rocket compté KO
    # → après 3 cycles il passait `down` et SORTAIT des polls API/SNMP, alors
    # qu'il routait le trafic et répondait à son API. Le sweep infra utilise donc
    # des paramètres FIABLES : plus de retries + timeout plus large. Le lot étant
    # petit, le surcoût est négligeable. Les LR gardent les défauts tolérants/
    # rapides de `ping_hosts_bulk` (leur down ne crée même pas d'incident).
    ping_infra_retries: int = 2        # fping -r : 3 tentatives au total
    ping_infra_timeout_ms: int = 1200  # fping -t : timeout par sonde (ms)

    # Re-confirmation ISOLÉE des devices suspectés down, sur les DEUX sweeps
    # (infra ET LR clients). Le faux "down" d'une radio saine vient du BURST
    # fping (la radio rate-limite TOUS les ICMP du paquet d'un coup). Avant de
    # compter un échec, on re-pingue chaque hôte suspect SEUL, hors burst, avec
    # un `ping` dédié : un équipement sain répond du premier coup. "down" reste
    # 100% basé sur le ping — mais sur un ping fiable (isolé). Coût NUL quand
    # tout répond (aucun suspect). Le fping groupé n'est plus qu'un PRÉ-FILTRE
    # rapide : il ne décide jamais seul qu'un device est down.
    #
    # Les LR en avaient encore plus besoin que l'infra : leur sweep tourne avec
    # les défauts tolérants/rapides de ping_hosts_bulk (-r 1 -t 800), et le
    # paquet est bien plus gros (~600 LR) → un LR sain, joignable en HTTPS,
    # restait "HORS LIGNE" des heures (constaté 2026-07-17).
    #
    # Réglages SÉPARÉS par famille : les deux sweeps tournent dans des process
    # distincts (scheduler_group "fast" vs "ping-lr") et n'ont ni le même profil
    # ni le même enjeu — l'infra seule ouvre des incidents. Aucun budget partagé,
    # donc régler les LR ne peut pas dégrader la mesure de l'infra.
    ping_infra_reconfirm_count: int = 2      # ping -c : sondes du re-check isolé
    ping_infra_reconfirm_timeout_s: int = 2  # ping -W : timeout par sonde (s)
    # Lot infra petit (quelques dizaines) → une seule vague suffit.
    ping_infra_reconfirm_concurrency: int = 50

    # LR clients : mêmes sondes, mais concurrence dimensionnée pour un GROS lot de
    # suspects (les vrais LR down côté abonné sont nombreux et c'est normal).
    # ~3 s par hôte mort × ceil(suspects/concurrence) doit rester <
    # client_ping_interval_seconds (ex. 400 suspects / 150 ≈ 3 lots ≈ 9 s).
    ping_client_reconfirm_count: int = 2
    ping_client_reconfirm_timeout_s: int = 2
    ping_client_reconfirm_concurrency: int = 150

    # Sonde LR → Internet — un seul job (`lr_internet_probe_job`) ouvre une
    # session SSH par LR par cycle et exécute `ping -c N` vers la cible
    # `lr_latency_target` (par défaut 8.8.8.8). Deux signaux en sortent :
    #
    #   - Transit (binaire) : si le ping échoue après `transit_probe_threshold`
    #     cycles consécutifs (anti-flap, défaut 2 cycles ≈ 2 min) → incident
    #     critique `lr_no_transit`.
    #   - Latence (continue) : si avg RTT ≥ `lr_latency_critical_ms` (défaut
    #     100 ms) pendant `lr_latency_failure_threshold` cycles consécutifs
    #     (défaut 3 cycles ≈ 3 min) → incident critique `lr_latency_high`.
    #
    # Cadence pilotée par `lr_latency_interval` (secondes, défaut 300).
    transit_probe_threshold: int = 2

    lr_latency_target: str = "8.8.8.8"
    lr_latency_ping_count: int = 5
    lr_latency_critical_ms: float = 100.0
    lr_latency_failure_threshold: int = 3
    # Intervalle de la sonde SSH transit/latence. Porté de 60 → 300 s : à 800+ LR
    # la fan-out SSH toutes les 60 s était la principale source de pression GIL.
    # Transit/latence n'ont pas besoin d'une granularité 60 s (anti-flap en
    # cycles). 5 min décharge massivement la boucle. Ajustable par .env.
    lr_latency_interval: int = 300

    # Notifications — WhatsApp via Ultramsg (https://ultramsg.com).
    # WhatsApp is the ONLY notification transport (email sending was removed from
    # the project): the pipeline resolves a single WhatsApp target (the group
    # below) and every notified infra incident lands there. The group id is a
    # WhatsApp group chat id of the form "1203630xxxxxxx@g.us".
    whatsapp_enabled: bool = False
    whatsapp_base_url: str = "https://api.ultramsg.com"
    whatsapp_instance_id: str = ""   # ex: instance12345
    whatsapp_token: str = ""         # Ultramsg instance token
    whatsapp_group_id: str = ""      # ex: 1203630xxxxxxx@g.us

    @property
    def whatsapp_configured(self) -> bool:
        """True only when every field needed to send a WhatsApp message is set."""
        return bool(
            self.whatsapp_enabled
            and self.whatsapp_instance_id
            and self.whatsapp_token
            and self.whatsapp_group_id
        )

    # Message WhatsApp aux clients (page /broadcast) — même instance Ultramsg que
    # les alertes, mais envoyé à CHAQUE abonné, un par un.
    # ⚠️ L'écart entre deux messages n'est pas un confort : WhatsApp bannit un
    # numéro qui envoie en rafale à des centaines de destinataires. 4 s ≈ 15
    # messages/min, ~1 h pour 800 clients. Ne pas descendre sous 2-3 s.
    client_broadcast_delay_seconds: float = 4.0
    # Cadence du job qui vide la file. Chaque passage envoie pendant au plus
    # (intervalle − 10 s), puis rend la main : un envoi d'une heure est découpé
    # en tours d'une minute, donc reprend tout seul après un redémarrage.
    client_broadcast_interval_seconds: int = 60
    # Interrupteur du « Message aux clients ». `false` = service arrêté
    # temporairement : la page l'annonce, aucun envoi ne peut être créé ni
    # relancé, et le job n'envoie plus rien. Un envoi déjà lancé est SUSPENDU,
    # pas annulé : ce qui n'est pas parti attend la réactivation (`true` puis
    # `dc up -d backend scheduler`, un simple restart ne relit pas le .env).
    client_broadcast_enabled: bool = True

    @property
    def whatsapp_direct_available(self) -> bool:
        """Instance + token suffisent pour écrire à un NUMÉRO.

        Distinct de `whatsapp_configured`, qui exige aussi le groupe des alertes
        et `WHATSAPP_ENABLED` : un envoi aux clients n'a besoin ni de l'un ni de
        l'autre, et couper les alertes ne doit pas couper ce canal-ci.
        """
        return bool(self.whatsapp_instance_id and self.whatsapp_token)

    # SNMP (Ubiquiti airMAX / LTU)
    snmp_default_community: str = "public"
    snmp_port: int = 161
    snmp_timeout: int = 5

    # TLS verification for device APIs (LTU Rocket HTTPS, UISP Power HTTPS).
    # False is the historical default because Ubiquiti devices ship with self-
    # signed certs. Flip to True once you have either uploaded a CA-signed
    # cert to each device or pinned fingerprints.
    tls_verify_devices: bool = False

    # Device credentials (UISP Power API, LTU HTTP API, LTU LR SSH) are stored
    # per-device in the `devices` table — not as global env vars. Polling jobs
    # skip a device whose credentials are missing and log a warning instructing
    # the operator to set them via PUT /api/v1/devices/{id}.

    # Default SSH credentials stamped on auto-discovered client LRs so the
    # transit probe can reach them right away. The password MUST come from the
    # environment — never hardcode it in source. Empty password ⇒ LRs are
    # created without SSH creds and the transit probe skips them until an
    # operator sets them via PUT /api/v1/devices/{id}.
    lr_default_ssh_username: str = "ubnt"
    lr_default_ssh_password: str = ""
    lr_default_ssh_port: int = 22

    # Fallback passwords tried (in order) when the LR's stored ssh_password
    # fails with AuthenticationException. Lets older LRs still using a
    # historical password keep working without each LR being re-credentialed
    # by hand. When a fallback authenticates, the LR's ssh_password column is
    # updated to the working value so subsequent cycles auth on the first try.
    # CSV. Default contains the legacy "A2HQ@4321" — extend via env if other
    # historical passwords are still in the field.
    lr_fallback_ssh_passwords: str = "A2HQ@4321"

    @property
    def lr_fallback_password_list(self) -> list[str]:
        """Parse lr_fallback_ssh_passwords into a non-empty list (or empty)."""
        return [p for p in self.lr_fallback_ssh_passwords.split(",") if p]

    # ── UISP controller sync ─────────────────────────────────────────────────
    # Periodic import of INFRASTRUCTURE devices (base-station Rockets, switches,
    # UISP Power, AF60 backhauls) from the UISP/UNMS controller so the operator
    # doesn't enter each AP/switch/power by hand. Subscriber stations (LTU-LR,
    # LiteBeam) are NOT imported — they keep coming from CPE auto-discovery.
    # Only name / IP / site come from UISP; credentials are stamped from the
    # per-family/site conventions below at CREATE time only, never overwriting an
    # existing device. A device that disappears from UISP is left untouched
    # (no delete, no deactivate). Auth: either UISP_API_TOKEN (preferred — UISP
    # → Settings → Users → API tokens, revocable) or UISP_USERNAME/PASSWORD.
    uisp_sync_enabled: bool = False
    uisp_base_url: str = ""          # e.g. https://13.62.145.152
    uisp_username: str = ""
    uisp_password: str = ""
    uisp_api_token: str = ""         # alternative to username/password
    # Token SÉPARÉ, avec droits d'ÉCRITURE, réservé à l'association
    # équipement ↔ client CRM (`uisp_assignment_service`). Tout le reste — dont
    # le sync quotidien qui parcourt 1300 équipements sans surveillance — garde
    # `uisp_api_token` en LECTURE : ainsi aucun job de fond ne peut modifier le
    # contrôleur, quoi qu'il arrive. Révocable sans interrompre la supervision.
    # Vide = repli sur `uisp_api_token` (qui doit alors être en écriture, sinon
    # l'assignation répond 403 avec la marche à suivre).
    uisp_write_api_token: str = ""
    uisp_verify_tls: bool = False    # controller usually has a self-signed cert
    # Inventory drifts slowly (new sites/APs are rare). The job runs ONCE at
    # scheduler startup (next_run_time=now) so a deploy imports immediately, then
    # daily at uisp_sync_hour (UTC — Mauritania is GMT/UTC+0, so 7 = 07:00 local).
    uisp_sync_hour: int = 7  # daily run time, 24h clock, UTC
    uisp_request_timeout: int = 30

    # Client-station import (subscriber LRs) into the `lrs` table, on the same
    # uisp_sync_job (runs after the infra import). Brings UISP's last-known
    # bridge/router mode + status for every client so /access stays complete and
    # accurate even when a Rocket/LR is down. Gated separately from the infra
    # sync (it pulls ~1000 rows). Imports the FULL roster UISP still lists
    # (UISP's /devices?role=station already drops de-provisioned stations).
    uisp_station_sync_enabled: bool = False

    # UISP site names to skip entirely. SEMICOLON-separated (not comma — UISP
    # site names themselves contain commas, e.g. "Bureau, A2"), case-insensitive.
    # Any device whose site matches is ignored by the sync — neither created nor
    # updated. Use for office/LAN sites whose gear (a desk switch, etc.) is
    # classified as infra but must not be supervised.
    uisp_ignored_sites: str = ""

    # Inter-site topology graph (/network-topology) — the site the layered layout
    # is rooted on. It CANNOT be derived: the Internet→HQ hop is not a UISP
    # data-link, so the controller has no idea which site faces upstream. When
    # ── Contrôle du solde CRM avant un DÉBLOCAGE client ─────────────────────
    # Avant de rétablir l'accès d'un abonné (`POST /fai/unblock` du système de
    # paiement ET bouton « Débloquer » du dashboard), on lit son dû dans le CRM
    # UISP : au-delà de `unblock_max_outstanding`, le déblocage est REFUSÉ.
    # ⚠️ L'API CRM (`/crm/api/v1.0/`) refuse le token NMS (401) : elle exige une
    # **App Key** à elle (CRM → Paramètres → Sécurité → App keys, en LECTURE),
    # envoyée en `X-Auth-App-Key`.
    # ⚠️ **Fermé par défaut** : CRM injoignable, réponse illisible ou clé absente
    # ⇒ déblocage REFUSÉ (décision opérateur). Seul un abonné SANS id CRM est
    # débloqué sans contrôle — il n'a aucun compte à interroger.
    unblock_balance_check_enabled: bool = True
    # Vide = `{uisp_base_url}/crm/api/v1.0` (le CRM est servi par le contrôleur).
    crm_api_url: str = ""
    crm_api_key: str = ""
    # Refus si le dû est STRICTEMENT supérieur à ce montant (150 → 150 passe).
    unblock_max_outstanding: float = 150.0
    # Court : l'appel est sur le chemin d'une requête que le système de paiement
    # attend, et un CRM lent doit se traduire par un refus clair, pas un 504.
    crm_request_timeout: int = 10

    # this site is absent from the graph, the layout falls back to the
    # highest-degree site and SAYS SO (`root_source`) — a silent fallback would
    # read as a deduction.
    topology_root_site: str = "A2 HQ"

    # Sync du CÂBLAGE inter-sites (data-links UISP → table `site_links`). Le
    # graphe ne bouge que lorsque le terrain pose un backhaul : une fois par jour
    # suffit largement. Sans ce sync, /topology interrogeait le contrôleur à
    # chaque affichage (~1300 équipements + ~1400 sites + ~1300 liens), et le
    # rafraîchissement de l'onglet le refaisait toutes les 2 minutes.
    # La SANTÉ des liaisons n'est pas concernée : elle reste lue en direct.
    # Débit (descendant + montant, Mb/s) au-dessus duquel une liaison inter-sites
    # est considérée comme ÉCOULANT du trafic — verte sur /topology ; en dessous
    # elle est debout mais inerte (jaune). Volontairement bas : un backhaul qui
    # porte des clients ne descend jamais aussi près de zéro, et il ne s'agit pas
    # de juger la charge mais de distinguer « ça passe » de « ça ne passe pas ».
    # ⚠️ Une liaison SANS relevé de débit (les liaisons fibre : un switch
    # n'expose aucun débit en SNMP) reste verte — « pas mesuré » n'est pas
    # « pas de trafic ».
    topology_traffic_min_mbps: float = 0.1

    topology_sync_enabled: bool = True
    topology_sync_hour: int = 7  # UTC (Mauritanie GMT) — à :30, après uisp_sync

    # LR subscription-plan sync (traffic-shaper rate caps read over SSH). The
    # plan changes rarely, and the read is a per-LR SSH round-trip (bounded by
    # lr_probe_concurrency), so a slow cadence is plenty. Runs once at scheduler
    # startup too (next_run_time=now), and is triggerable on demand via POST
    # /devices/plans/sync.
    lr_plan_sync_interval_minutes: int = 2880  # 48 h

    # Credential conventions stamped on a device CREATED by the UISP sync.
    # Rocket password is per-site: {site} is the code extracted from the UISP
    # site name ("A2 SNDE" → "SNDE") → "A2SNDE@4321$A2". Switches need no creds
    # (SNMP-only, community auto-filled). Override any of these via env.
    # Clé d'enrôlement du contrôleur (UISP → Paramètres → Équipements → « clé
    # UISP »), de la forme `wss://<hôte>:443+<jeton>+<option TLS>`. UNE seule
    # valeur pour tout le parc : c'est un identifiant du contrôleur, pas de
    # l'équipement. Posée sur un CPE par `ssh_service.set_uisp_key` pour le faire
    # apparaître dans l'inventaire. ⚠️ Après adoption, le contrôleur remplace
    # cette clé par une clé propre à l'équipement — ne jamais s'en servir pour
    # tester si un CPE est déjà enrôlé (il ne la porte plus). Vide = enrôlement
    # indisponible (l'API répond 409 plutôt que d'écrire une config vide).
    uisp_device_key: str = ""

    uisp_rocket_ssh_username: str = "ubnt"
    uisp_rocket_ssh_password_template: str = "A2{site}@4321$A2"
    uisp_power_api_username: str = "ubnt"
    uisp_power_api_password: str = "A2@uispp2025"
    uisp_af60_ssh_username: str = "ubnt"
    uisp_af60_ssh_password: str = "A2F60@4321"

    # Mots de passe de repli essayés (dans l'ordre) quand le `ssh_password` stocké
    # d'un AF60 échoue à l'auth de l'API UDAPI (HTTP 403). Même principe que le
    # fallback SSH des LR (`lr_fallback_ssh_passwords`) : plusieurs AF60 du parc
    # ont été flashés avec une variante suffixée du mot de passe de convention
    # (constaté 2026-08-03 : 17 AF60 en 403 avec le seul `A2F60@4321`). Quand un
    # repli authentifie, il est PROMU sur la fiche (`ssh_password`) → le cycle
    # suivant auth du premier coup. CSV. ⚠️ Les valeurs contiennent un `$` : sûr
    # ici (défaut Python littéral) mais à ÉCHAPPER si surchargé via `.env`
    # (docker-compose substitue `$VAR`) — préférer la surcharge par ce défaut.
    af60_fallback_api_passwords: str = "A2F60@4321$A2,A2F60@4321$a2"

    @property
    def af60_fallback_password_list(self) -> list[str]:
        """Parse af60_fallback_api_passwords into a list (possibly empty)."""
        return [p for p in self.af60_fallback_api_passwords.split(",") if p]

    @property
    def uisp_ignored_site_set(self) -> set[str]:
        """Normalised (lower/trimmed) set of UISP site names to skip.

        Semicolon-separated because UISP site names contain commas ("Bureau, A2").
        """
        return {s.strip().lower() for s in self.uisp_ignored_sites.split(";") if s.strip()}

    # Client internet block — the enforcement job re-asserts the LAN-port
    # shutdown on every LR marked client_blocked, so a block survives an LR
    # reboot (the port comes back UP on boot) and retries blocks that could
    # not be applied at click time. The block *state* itself lives per-LR in
    # the DB (lrs.client_blocked) — only the loop's on/off + cadence is env.
    client_block_enforcement_enabled: bool = True
    client_block_enforce_interval: int = 120

    # A LR abandoned on a structural SSH failure (wrong password, host-key
    # mismatch) is normally skipped every cycle — retrying a login that the LR
    # keeps rejecting is pure noise. But some of those DO recover on their own:
    # a re-flashed LR regenerates its host key (self-healed via MAC re-pinning
    # in ssh_service._open_transport), or a technician fixes the device/creds
    # out of band. So we re-attempt an abandoned LR once every N hours — slow
    # enough to stay quiet, often enough to heal without a manual unstick.
    client_block_abandon_retry_hours: int = 6

    # Relais du ROUTEUR quand la coupure n'est plus reconfirmée sur le LR depuis
    # N minutes (client_block_service.block_confirmation_stale). Le renforcement
    # reconfirme toutes les 120 s : 30 min = une quinzaine d'échecs d'affilée.
    # Sans cette règle, un LR jamais abandonné mais dont le SSH échoue sans fin
    # (cas BOUDOUKAMARA, 2026-12-21) n'était couvert par personne : un reboot lui
    # rendait l'accès. 0 = règle désactivée. ⚠️ Rester bien au-dessus de la durée
    # d'un tour du renforcement, sinon un tour lent poserait des règles inutiles.
    client_block_router_fallback_after_minutes: int = 30

    # Default block flavour applied when the operator doesn't pick one:
    #   "full"          → shut the LR LAN port (total cut).
    #   "whatsapp_only" → iptables allowlist (DNS + Meta ranges) so the client
    #                     keeps WhatsApp while the rest of internet is cut.
    client_block_default_mode: str = "full"

    # IPv4 ranges left reachable in whatsapp_only mode. WhatsApp has no
    # isolable CIDR: its servers (messages, media, call relays) live in Meta's
    # AS32934, shared with Facebook/Instagram — allowing these ranges makes
    # WhatsApp fully work but also lets FB/IG through (documented, accepted:
    # IP-level filtering on airOS/LTU cannot separate them). DNS (UDP/TCP 53)
    # is always allowed in addition to these so names resolve. Comma-separated;
    # tune if Meta publishes new prefixes.
    #
    # 57.144.0.0/15 and 163.70.128.0/17 were added 2026-05-19 after a field
    # test showed WhatsApp messages dropping: the production MikroTik
    # address-list of "Whatsapp" peers contained dozens of live IPs in
    # 57.144.x / 57.145.x and 163.70.128.x / 163.70.151.x that the previous
    # CIDR list missed entirely. These are Meta's more recent IPv4 blocks.
    whatsapp_allow_cidrs: str = (
        "31.13.24.0/21,31.13.64.0/18,31.13.96.0/19,45.64.40.0/22,"
        "57.144.0.0/15,"
        "66.220.144.0/20,69.63.176.0/20,69.171.224.0/19,74.119.76.0/22,"
        "102.132.96.0/20,103.4.96.0/22,129.134.0.0/16,157.240.0.0/16,"
        "163.70.128.0/17,"
        "173.252.64.0/18,179.60.192.0/22,185.60.216.0/22,204.15.20.0/22"
    )

    @property
    def whatsapp_allow_cidr_list(self) -> list[str]:
        """Parse whatsapp_allow_cidrs into a clean list of CIDR strings."""
        return [c.strip() for c in self.whatsapp_allow_cidrs.split(",") if c.strip()]

    # Domains resolved to 0.0.0.0 by the LR's dnsmasq in whatsapp_only mode.
    # Field-verified necessity (2026-05-19): the Meta IP allowlist alone lets
    # Facebook/Instagram through because they share Meta's IP space with
    # WhatsApp. Returning 0.0.0.0 at DNS time makes the client's TCP connect
    # to 0.0.0.0 fail immediately — FB/IG cannot establish a session even
    # though their IPs would have passed the iptables allowlist. Extend if
    # Meta ships new top-level domains for FB/IG/Threads etc.
    blocked_domains_whatsapp_only: str = (
        "facebook.com,fbcdn.net,fbsbx.com,fb.com,fb.gg,"
        "messenger.com,instagram.com,cdninstagram.com,threads.net"
    )

    @property
    def blocked_domains_whatsapp_only_list(self) -> list[str]:
        """Parse blocked_domains_whatsapp_only into a clean list of domains."""
        return [d.strip() for d in self.blocked_domains_whatsapp_only.split(",") if d.strip()]

    # ── Content block catalogue (per-category destination filter) ────────────
    # Independent feature from the whatsapp_only/full block: the operator picks
    # services to DNS-poison per client (client stays online for everything
    # else). One CSV of domains per category; a client's `blocked_categories`
    # (JSON list of the keys below) selects which sets to apply on its LR.
    # Tune the domain sets here without a redeploy (env override).
    #
    # ⚠️ Il n'y a PAS de categorie « google » (retiree le 2026-08-25, decision
    # operateur) : couper google.com emporte gstatic/googleapis, donc reCAPTCHA,
    # les cartes integrees et les polices — soit une grande partie du web pour
    # l'abonne, bien au-dela de ce que l'operateur croyait cocher. Ne pas la
    # reintroduire sans cette conversation.
    content_block_domains_facebook: str = (
        "facebook.com,fbcdn.net,fbsbx.com,fb.com,fb.gg,fb.watch,"
        "messenger.com,instagram.com,cdninstagram.com,threads.net"
    )
    content_block_domains_whatsapp: str = "whatsapp.com,whatsapp.net,wa.me"
    # TikTok — l'appli ne tient pas dans `tiktok.com`. Elle ouvre son flux vidéo
    # sur les CDN ByteDance, son API sur `tiktokv.*` (une zone par région de
    # résidence des données : .com / .us / .eu) et sa télémétrie sur `*snssdk`
    # et `byteoversea` : couper le seul domaine de marque laisse l'appli tourner.
    #
    # AUDIT DES ZONES du 2026-08-25 — chaque entrée est rattachée à ByteDance
    # par une PREUVE, jamais par la ressemblance du nom :
    #   • serveurs de noms IDENTIQUES à ceux de tiktok.com (grappes Akamai
    #     a1-97/a12-66/a13-67/a18-64/a6-65 et a1-156/a12-65/a16-66/a2-67/a3-64,
    #     `hostmaster.<zone>` dans le SOA) : tiktokv.{com,us,eu},
    #     tiktokcdn{,-us,-eu,-in}.com, ttwstatic.com, ttlivecdn.com,
    #     ibyteimg.com, byteintlapi.com, tiktokw.us, tiktokd.org,
    #     tiktok{,global}shop.com, tiktokmusic.app (SPF Larksuite = ByteDance) ;
    #   • hostmaster.akamai.com + google-site-verification ByteDance :
    #     ibytedtos.com, byteoversea.{com,net} ;
    #   • famille statique/télémétrie historique (AliDNS hichina ou AWS, jeton
    #     globalsign commun) : snssdk.com, isnssdk.com, pstatp.com, ipstatp.com.
    #
    # ⚠️ ZONES ÉCARTÉES, et pourquoi — ne pas les rajouter sans refaire l'audit :
    #   • `tiktokcdn.us` : NS Cloudflare, AUCUN lien avec les grappes ByteDance
    #     → un tiers qui a déposé un nom ressemblant. La bloquer couperait un
    #     site sans rapport chez l'abonné.
    #   • `bytedance.com`, `capcut.com`, `lemon8-app.com` : ByteDance, mais
    #     d'AUTRES produits que l'abonné peut légitimement utiliser — même
    #     raisonnement que le retrait de la catégorie « google ».
    #   • `bytecdn.cn` : CDN Chine, hors du chemin de TikTok international.
    #   • `sgpstatp.com`, `muscdn.com` : AWS générique, aucune preuve de
    #     rattachement, et rien qui y réponde — on ne bloque pas sur une
    #     ressemblance de nom.
    #   • `akamaized.net`, `appspot.com` et tout CDN MUTUALISÉ : on couperait
    #     des milliers de services tiers.
    content_block_domains_tiktok: str = (
        "tiktok.com,tiktokv.com,tiktokv.us,tiktokv.eu,"
        "tiktokcdn.com,tiktokcdn-us.com,tiktokcdn-eu.com,tiktokcdn-in.com,"
        "ttwstatic.com,ttlivecdn.com,ibytedtos.com,ibyteimg.com,"
        "byteoversea.com,byteoversea.net,byteintlapi.com,"
        "tiktokw.us,tiktokd.org,tiktokshop.com,tiktokglobalshop.com,"
        "snssdk.com,isnssdk.com,pstatp.com,ipstatp.com,"
        "musical.ly,tiktokmusic.app"
    )
    # Snapchat — l'API et le web vivent sous `snapchat.com`, mais les médias
    # (photos, Stories, Spotlight) partent des CDN `sc-cdn.net` / `sc-jpl.com`,
    # les statiques de `sc-static.net`, et les avatars de `bitmoji.com`
    # (Snap Inc.). AUDIT DU 2026-08-25 — toutes ces zones existent et sont
    # tenues par Snap : AWS Route 53 + `v=spf1 -all` + jetons de vérification
    # Snap pour les zones techniques, MarkMonitor (registrar de marque) pour
    # `snapchat.net` / `snapchat.co`. `feelinsonice.com` est l'ancien domaine
    # d'API de Snapchat, toujours déposé par Snap : dormant, gardé parce qu'une
    # zone dormante ne coûte que deux lignes et couvre sa réactivation.
    #
    # ⚠️ ZONES ÉCARTÉES : `snapchat.dev` (NS Cloudflare, hors infrastructure
    # Snap — un tiers), `sc-gw.com` et `sc-corp.net` (AWS générique / domaine
    # interne d'entreprise : aucune preuve d'usage par l'appli), `spectacles.com`
    # (les lunettes Snap, un autre produit — on bloque Snapchat, pas Snap Inc.).
    content_block_domains_snapchat: str = (
        "snapchat.com,snapchat.net,snapchat.co,"
        "sc-cdn.net,sc-jpl.com,sc-static.net,"
        "snap.com,snapkit.com,snap-dev.net,snapads.com,"
        "bitmoji.com,feelinsonice.com"
    )
    # YouTube ne peut se distinguer de Google QUE par le DNS : les deux résolvent
    # dans AS15169, donc aucun filtre par IP ne les séparerait. Bloquer YouTube
    # ne doit pas emporter la recherche, Drive ou Maps — d'où cette liste étroite.
    #
    # AUDIT DES ZONES du 2026-08-25. ⚠️ Ici la preuve de PROPRIÉTÉ ne sert à
    # rien (tout est `ns1..4.google.com`, y compris `gstatic.com` et
    # `googleapis.com`) : la question n'est pas « à qui » mais « à QUOI SERT »
    # la zone. Deux contrôles ont donc été faits sur chaque candidate.
    #
    # 1) La zone SERT-ELLE du contenu, ou ne fait-elle que REDIRIGER ? Une zone
    #    qui répond 301 vers `youtube.com` est déjà morte une fois `youtube.com`
    #    empoisonné — l'ajouter n'apporte rien et coûte deux lignes dnsmasq par
    #    abonné. Vérifié en HTTP :
    #      youtubekids.com            200 — SERT (appli YouTube Kids)  → bloqué
    #      youtube-nocookie.com/embed 200 — SERT (lecteur embarqué)    → bloqué
    #      yt.be / withyoutube.com / youtubegaming.com / youtube.tv /
    #      youtubego.com              301/302 → youtube.com            → inutile
    #      youtubeeducation.com       404, rien de servi                → inutile
    #    ⚠️ MÊME RAISON pour les dizaines de ccTLD (`youtube.fr`, `youtube.ma`…) :
    #    vérifié, ce sont des 301 vers `youtube.com`. Les énumérer serait sans fin
    #    ET sans effet. (`youtu.be` est gardé bien qu'il redirige : c'est le lien
    #    de partage que les gens cliquent, autant qu'il meure au premier saut.)
    #
    # 2) La zone est-elle EXCLUSIVEMENT YouTube ? C'est ce qui interdit
    #    `gstatic.com`, `googleusercontent.com`, `gvt1/gvt2.com` et surtout
    #    `googleapis.com` en entier. Les quatre sous-domaines `*.googleapis.com`
    #    listés ci-dessous sont eux SPÉCIFIQUES à YouTube, et dnsmasq honore la
    #    règle la plus précise : ils meurent sans toucher `maps.googleapis.com`.
    #      youtubei.…                 API de l'appli mobile
    #      youtube.…                  API Data v3 (clients tiers type NewPipe)
    #      youtubeembeddedplayer.…    lecteur embarqué dans les applis
    #      youtubekids.…              API de l'appli Kids
    #
    # ⚠️ COLLATÉRAL ASSUMÉ : `googlevideo.com` est le CDN qui sert les octets de
    # la vidéo — sans lui la lecture continue, donc il est indispensable. Il
    # porte aussi, croit-on, l'aperçu vidéo de Drive/Photos (NON vérifié chez
    # nous) ; idem `ggpht.com`, hérité de Picasa. Le contraire — laisser la
    # vidéo passer pour préserver un aperçu Drive — n'aurait aucun sens.
    #
    # ⚠️ Bloquer YouTube emporte NÉCESSAIREMENT YouTube Kids : l'appli enfants
    # tire ses vidéos du même `googlevideo.com`. On ne peut donc pas « couper
    # YouTube en laissant Kids » — inutile d'essayer, c'est physique.
    #
    # ⚠️ ZONES ÉCARTÉES qui ressemblent : `yt3.com` (parking Parklogic),
    # `ytstatic.com` (share-dns), `youtubecreators.com` (en vente sur Afternic)
    # n'appartiennent PAS à Google. `yt3` n'existe que comme nom d'hôte sous
    # `ggpht.com`, déjà couvert.
    content_block_domains_youtube: str = (
        "youtube.com,youtu.be,youtubekids.com,youtube-nocookie.com,"
        "ytimg.com,googlevideo.com,ggpht.com,"
        "youtubei.googleapis.com,youtube.googleapis.com,"
        "youtubeembeddedplayer.googleapis.com,youtubekids.googleapis.com"
    )
    content_block_domains_telegram: str = "telegram.org,telegram.me,t.me,telesco.pe,tdesktop.com"

    # Upstream resolver the LR's dnsmasq forwards the ALLOWED domains to when the
    # filter runs in "allowlist" direction (everything is poisoned to 0.0.0.0 by
    # a catch-all, so the exceptions need a real resolver to answer them).
    content_block_allow_resolver: str = "8.8.8.8"

    # Family-safe resolvers used by the per-client "block adult content (18+)"
    # option: the LR's dnsmasq forwards upstream to these (in order), which
    # maintain the adult-domain categorisation themselves. Default = Cloudflare
    # for Families (field-verified reachable from an LTU LR, 2026-07-27). The
    # LR's own resolver is added automatically after these as an availability
    # fallback (read live from its resolv.conf). Comma-separated.
    content_block_family_resolvers: str = "1.1.1.3,1.0.0.3"

    @property
    def content_block_family_resolver_list(self) -> list[str]:
        """Parse content_block_family_resolvers into a clean list of IPs."""
        return [r.strip() for r in self.content_block_family_resolvers.split(",") if r.strip()]

    def content_block_catalog(self) -> dict[str, list[str]]:
        """Return {category_key: [domains]} for every known content-block service."""
        return {
            key: [
                d.strip()
                for d in getattr(self, f"content_block_domains_{key}").split(",")
                if d.strip()
            ]
            for key in CONTENT_BLOCK_LABELS
        }

    def content_block_label(self, key: str) -> str:
        """Human label for a content-block key (key itself if unknown).

        Couvre aussi la pseudo-plateforme `adult`, absente du catalogue de
        domaines mais exposée comme une plateforme par l'API tierce.
        """
        if key == ADULT_CONTENT_KEY:
            return ADULT_CONTENT_LABEL
        return CONTENT_BLOCK_LABELS.get(key, key)

    def content_block_description(self, key: str) -> str:
        """One-line description of what a content-block key covers."""
        if key == ADULT_CONTENT_KEY:
            return ADULT_CONTENT_DESCRIPTION
        return CONTENT_BLOCK_DESCRIPTIONS.get(key, "")

    def content_block_domains_for(self, keys: list[str]) -> list[str]:
        """Deduplicated union of domains for the given category keys (unknown keys ignored)."""
        catalog = self.content_block_catalog()
        seen: dict[str, None] = {}  # dict preserves insertion order, dedups
        for key in keys:
            for domain in catalog.get(key, ()):
                seen.setdefault(domain, None)
        return list(seen)

    # Switch port monitoring is configured per-UispSwitch in the database
    # (max_ports / rocket_port_index / port_min_speed_mbps). No global defaults.
    #
    # WHICH ports get monitored is auto-detected: switch_port_mapping_job reads
    # each switch's MAC forwarding table and records, per supervised device,
    # the port it is cabled to (devices.uplink_switch_port). Without it only
    # `rocket_port_index` was watched — a column nothing ever filled, so in
    # practice no port on no switch was ever evaluated.
    switch_port_mapping_enabled: bool = True
    # Hourly is plenty: cabling changes when someone visits the site. The pass
    # costs ~1 SNMP GET per infra device per switch.
    switch_port_mapping_interval_minutes: int = 60

    # Anomaly thresholds — radio link (LTU Rocket / LTU LR)
    # Operator-mandated bands (2026-05-21) : warning quand le signal descend
    # entre -75 et -80 dBm, critical strictement sous -80 dBm. Pas de
    # distance-banding (la grille -55/-62/-68/-73/-78 a été retirée car elle
    # divergeait de ces seuils sur les liens courts).
    signal_warning_dbm: int = -75   # below → warning incident
    signal_critical_dbm: int = -80  # below → critical incident
    # Plafond « bien/excellent » pour la classification qualitative du signal
    # exposée par GET /client-signal (consommée par un système tiers). Réutilise
    # warning/critical pour les bandes basses ; ce seuil sépare « bien » (> -65)
    # d'« excellent » (≥ -65). Voir services/client_signal_service.classify_signal.
    signal_excellent_dbm: int = -65  # ≥ → excellent
    # Bandes de qualité de la LATENCE mesurée EN DIRECT par GET /client-signal
    # (ping du LR vers `lr_latency_target`). Grille opérateur 2026-07-22, en ms :
    # < 80 excellent | 80-100 très bien | 100-120 bien | 120-150 mauvaise |
    # ≥ 150 catastrophique. Bornes propres à cette API : elles décrivent une
    # qualité de service à un tiers, elles n'ouvrent aucun incident (l'alerting
    # reste piloté par lr_latency_critical_ms).
    client_signal_latency_excellent_ms: float = 80.0
    client_signal_latency_very_good_ms: float = 100.0
    client_signal_latency_good_ms: float = 120.0
    client_signal_latency_bad_ms: float = 150.0
    # Taille d'échantillon de la mesure live. Volontairement DISTINCT de
    # lr_latency_ping_count (sonde de fond, réglable pour tenir la cadence du
    # job) : le contrat exposé au tiers est « 5 paquets de 56 octets ».
    client_signal_ping_count: int = 5
    # Tolerance band on signal: an incident opens only when the signal is
    # this many dBm *below* the threshold, so a small dip at the boundary
    # is absorbed instead of flapping into an incident. Default 0 = strict
    # thresholds (anti-flap delegated to signal_failure_threshold cycles).
    signal_tolerance_dbm: float = 0.0
    ccq_warning_pct: int = 75       # below → warning incident
    ccq_critical_pct: int = 50      # below → critical incident
    # Hysteresis band for ccq_low / ccq_ul_low: opens at threshold − this,
    # resolves only at the nominal threshold. 0 = strict.
    ccq_tolerance_pct: float = 5.0

    # Anomaly thresholds — CINR (dB)
    cinr_warning_db: float = 20.0   # below → warning
    cinr_critical_db: float = 10.0  # below → critical
    # Hysteresis band for cinr_low / cinr_ul_low: opens at threshold − this,
    # resolves only at the nominal threshold. 0 = strict.
    cinr_tolerance_db: float = 3.0

    # Anomaly thresholds — link capacity (% of ideal/rated capacity)

    # Per-LR link floors — single source shared by the lr-health page
    # classification AND the lr_link_substandard alert rule. Below any of
    # these (30-day mean for the page, live mean for the rule) = bad link.
    #
    # link_potential et débit RX sont déclinés par famille radio (2026-05-21) :
    # le matériel LTU et l'airMAX (Litebeam) ne supportent pas les mêmes
    # bornes — un Litebeam à 45 % de link_potential reste exploitable alors
    # qu'un LTU à 45 % est franchement dégradé.
    lr_link_potential_min_pct_ltu: float = 50.0     # LTU floor (%)
    lr_link_potential_min_pct_airmax: float = 40.0  # airMAX floor (%)
    lr_total_capacity_min_mbps: float = 60.0        # total_capacity_mbps floor

    # Débit RX (mcs idx) — LTU : critical seul ; airMAX : warning + critical.
    lr_rx_rate_critical_idx_ltu: float = 6.0    # LTU < 6 → critical (no warn)
    lr_rx_rate_warning_idx_airmax: float = 6.0  # airMAX : 4 ≤ rx < 6 → warning
    lr_rx_rate_critical_idx_airmax: float = 4.0 # airMAX < 4 → critical

    # Capacité max d'un Rocket (page /capacity + rapport PDF des saturés) — l'AP
    # de base station est saturé quand ses clients installés ATTEIGNENT le seuil.
    # Le seuil est une FORMULE déclinée par famille radio : base à 10 MHz, puis
    # +`per_10mhz` clients par tranche de +10 MHz de largeur de canal. La largeur
    # est lue en direct depuis l'API (LTU channelWidth.tx / airMAX chwidth) et
    # arrondie au multiple de 10 MHz le plus proche ; une largeur < 10 MHz n'a
    # pas de seuil défini → Rocket « indéterminé ». Ex. (base LTU 15 / airMAX
    # 10, step 5) : LTU 10→15, 20→20, 30→25 ; airMAX 10→10, 20→15, 40→25.
    # Surchargables via la page Seuils. (Plus aucune alerte : rocket_client_overload
    # supprimé le 2026-09-25.)
    rocket_overload_clients_ltu_base: int = 15
    rocket_overload_clients_airmax_base: int = 10
    rocket_overload_clients_per_10mhz: int = 5

    # Anomaly thresholds — airFiber 60 (AF60-LR) backhaul, lien 60 GHz.
    # Le 60 GHz a des plages très différentes du sub-6 GHz : le signal idéal
    # tourne ~-43 dBm, un linkScore de ~40 % reste exploitable, et un lien sain
    # fait > 1 Gbps. Défauts volontairement conservateurs (validés terrain le
    # 2026-06-05 contre un lien réel à -67 dBm / SNR 12 / 41 % / 3,3 Gbps : reste
    # vert). Surchargables via la page Seuils.
    af60_signal_warning_dbm: int = -70    # below → warning
    af60_signal_critical_dbm: int = -75   # below → critical
    af60_signal_tolerance_dbm: float = 0.0
    af60_snr_warning_db: float = 10.0     # below → warning
    af60_snr_critical_db: float = 6.0     # below → critical
    af60_snr_tolerance_db: float = 0.0
    # Lien dégradé (consolidé) : potentiel sous ce plancher OU capacité totale
    # sous ce plancher → critique. ⚠️ Depuis le 2026-08-05 `total_capacity_mbps`
    # est la MOYENNE des deux sens (lien TDD), plus leur somme — le firmware
    # affiche lui-même la moyenne (« TOTAL CAPACITY » du dashboard airFiber). Le
    # plancher a donc été HALVÉ 1950 → 975 pour garder EXACTEMENT le même verdict
    # qu'avant : `(dl+ul) < 1950` ⟺ `moyenne < 975`. ⚠️ N'est PLUS aligné sur le
    # seuil d'affichage `af60_capacity_display_min_mbps`, repassé à 1950 (moyenne)
    # le 2026-09-21 : l'affichage est plus strict que l'alerte, délibérément.
    af60_link_potential_min_pct: float = 30.0
    af60_total_capacity_min_mbps: float = 975.0

    # SATURATION du lien — occupation en TEMPS D'ANTENNE (`link_occupancy_pct`,
    # dérivé dans af60_api_service : dl_débit/dl_capacité + ul_débit/ul_capacité).
    # Orthogonal à `af60_total_capacity_min_mbps` ci-dessus : celui-là dit que le
    # tuyau a RÉTRÉCI, celui-ci qu'il est PLEIN. Un lien à 1,9 Gb/s de capacité
    # peut être saturé, un lien à 600 Mb/s peut être au repos.
    #
    # ⚠️ Seuils bien SOUS 100 %, pour deux raisons indépendantes : (1)
    # l'ordonnanceur TDD ne peut pas donner tout le temps d'antenne à un seul
    # sens (intervalles de garde, balises, minimum pour le sens opposé), donc la
    # saturation réelle arrive avant que la formule n'atteigne 100 ; (2) sur un
    # lien radio la latence se dégrade bien avant le remplissage — alerter à
    # 95 % reviendrait à alerter quand les clients se plaignent déjà.
    af60_occupancy_warning_pct: float = 75.0
    af60_occupancy_critical_pct: float = 90.0

    # Liens P2P LiteBeam (device_type ptp_litebeam) : plancher
    # de capacité totale (Mbps) sous lequel le lien inter-site est jugé dégradé
    # (p2p_link_substandard, notifié WhatsApp). Équivalent airMAX du plancher AF60
    # 1.95 Gb/s — un backhaul airMAX porte beaucoup moins, d'où un seuil dédié.
    # Sert à la fois à l'alerte ET à l'affichage de la section liens inter-sites.
    airmax_backhaul_capacity_min_mbps: float = 150.0

    # Seuil d'AFFICHAGE de la section « Liaisons entre sites » de /lr-health :
    # un AF60 dont la dernière capacité totale est < ce plancher y est surfacé
    # (critère unique, sur la dernière valeur en base — pas de fetch live).
    # ⚠️ `total_capacity_mbps` = MOYENNE des deux sens (lien TDD, cf.
    # af60_api_service). Le plancher avait été HALVÉ 1950 → 975 en même temps
    # que le calcul (2026-08-05) ; REPASSÉ à 1950 le 2026-09-21 (décision
    # opérateur) : une moyenne sous 1,95 Gb/s EST une liaison dégradée. Cas
    # fondateur : F60 CT2↔PK1 à dl 1801 / ul 600 (moyenne 1200) passait pour
    # saine. ⚠️ Plancher d'AFFICHAGE seulement (/site-links, /topology) — l'alerte
    # WhatsApp `af60_link_substandard` garde `af60_total_capacity_min_mbps`.
    af60_capacity_display_min_mbps: float = 1950.0

    # Anomaly thresholds — RX/TX error rate (errors / total bytes, %)
    rx_tx_error_warning_pct: float = 1.0    # above → warning
    rx_tx_error_critical_pct: float = 5.0   # above → critical

    # Anti-flap: consecutive bad cycles required before opening an alert
    # (0 = immediate, 1 = after first bad cycle, 2 = after second, etc.)
    signal_failure_threshold: int = 2
    cinr_failure_threshold: int = 2
    ccq_failure_threshold: int = 2
    error_failure_threshold: int = 2
    radio_degraded_failure_threshold: int = 2
    # link_potential/capacity/RX-rate are very volatile → debounce hard:
    # opens on the 5th consecutive bad cycle (count > 4), ~5 min sustained.
    lr_link_substandard_failure_threshold: int = 4
    # airFiber 60 anti-flap.
    af60_signal_failure_threshold: int = 2
    af60_snr_failure_threshold: int = 2
    af60_link_down_failure_threshold: int = 2
    af60_link_substandard_failure_threshold: int = 3
    # Saturation : les DEUX opérandes du ratio sont bruités (capacité quantifiée
    # qui saute d'un cran de MCS, débit instantané mesuré à ×1,7 d'amplitude
    # entre deux relevés à 8 s d'intervalle le 2026-08-12) → une rafale ne doit
    # jamais ouvrir. Ouvre au 4e cycle consécutif (count > 3), soit ~4 min de
    # saturation tenue au poll AF60 de 60 s.
    af60_occupancy_failure_threshold: int = 3
    # Lien P2P airMAX dégradé : capacité volatile → débounce sur 4e cycle (count>3).
    p2p_link_substandard_failure_threshold: int = 3

    # Throughput anomaly — detect sudden drops vs exponential moving average

    # Anomaly thresholds — UISP Power
    # Politique 2026-06-11 : deux alertes batterie DISTINCTES, toutes deux
    # critiques + notif immédiate, évaluées par batterie connectée :
    #   - batterie INTERNE (Li-Ion UPS) < battery_internal_critical_pct (50 %)
    #   - batterie EXTERNE (banc plomb) < battery_external_critical_pct (30 %)
    battery_internal_critical_pct: int = 50  # Li-Ion UPS interne
    battery_external_critical_pct: int = 30  # banc plomb externe
    # Legacy (ancienne alerte unique) — conservés pour compat, plus utilisés.
    battery_warning_pct: int = 30   # below → warning
    battery_critical_pct: int = 10  # below → critical

    # Security audit log — the FastAPI middleware records every mutating
    # request (POST/PUT/PATCH/DELETE on /api/v1/...) into the audit_log table.
    # The companion detection job (security_anomaly_detection_job) counts rows
    # per client IP over a sliding window and notifies operators when the
    # threshold is exceeded.
    audit_log_enabled: bool = True
    audit_anomaly_window_minutes: int = 5
    audit_anomaly_max_mutations: int = 50
    audit_anomaly_check_interval_seconds: int = 60
    # Per-IP cooldown — a sustained attack must not fire one alert per check.
    audit_anomaly_alert_cooldown_minutes: int = 30

    # LEGACY — les deux matviews de consommation (client_consumption_30d / _7d)
    # et leurs REFRESH ont ete SUPPRIMES le 2026-09-25 : les fenetres 7 j et
    # 30 j sont servies par le resume quotidien. Ces reglages ne pilotent plus
    # rien ; ils restent declares pour qu'un .env qui les porte encore ne fasse
    # pas echouer le demarrage (pydantic-settings rejette les cles inconnues).
    client_consumption_refresh_hour: int = 3
    client_consumption_matview_refresh_interval_minutes: int = 15

    # Heure UTC du RESUME QUOTIDIEN de consommation (client_consumption_daily) :
    # totalise la journee de la veille, une fois pour toutes. 2 h UTC, donc AVANT
    # les REFRESH de matviews (3 h et 4 h) : les trois lisent device_metrics et
    # se disputeraient le disque. Voir models/client_consumption_daily.py.
    client_consumption_daily_rollup_hour: int = 2
    # Nombre maximal de journees rattrapees en un passage (conteneur arrete
    # plusieurs jours, job en echec). Borne le cout d'un seul reveil : au-dela,
    # le rattrapage se poursuit la nuit suivante. L'historique ancien se remplit
    # avec scripts/backfill_consumption_daily.py, pas ici.
    client_consumption_daily_max_catchup_days: int = 7

    # LEGACY (meme raison que ci-dessus).
    client_consumption_7d_refresh_interval_minutes: int = 15

    # RETENTION sur device_metrics — active depuis le 2026-09-25, apres que le
    # resume quotidien (client_consumption_daily) a repris toute la
    # consommation. C'etait la SEULE table du projet qui grossissait sans fin
    # (58,4 M lignes / 5,9 Go au 2026-09-24), parce qu'une consommation se
    # CALCULE par differences successives : la purger avant le resume aurait
    # efface l'historique pour de bon.
    #
    # 33 jours = 30 + 3 de marge. Ce n'est PAS un choix de confort : les
    # fenetres de /clients sont GLISSANTES, donc le bord le plus ancien de
    # « 30 jours » se calcule en direct sur des releves de 30 jours. Purger
    # plus court rendrait ce bord vide et le total serait amputé — jusqu'a
    # 24 h de consommation en moins, en silence. Le job s'en protege : son
    # plancher est DERIVE de `consumption_service.deepest_raw_window_days()`,
    # il releve ce reglage s'il est trop court et le journalise.
    #
    # /!\ La purge ne touche QUE les 4 compteurs d'octets
    # (consumption_service.COUNTER_METRICS) : toutes les autres metriques sont
    # ECRASEES EN PLACE, donc les purger sur une date ferait perdre sa derniere
    # valeur connue a un equipement qui n'est plus interroge.
    device_metrics_retention_enabled: bool = True
    device_metrics_retention_days: int = 33
    device_metrics_retention_interval_minutes: int = 360

    # Equipment flapping — flap_detection_job counts the availability incidents
    # (rocket_down / switch_down / device_unreachable / uisp_power_unreachable /
    # airmax_down) a device has accumulated over the last flap_window_hours. A
    # device with more than flap_threshold_24h of them is unstable (repeated
    # down/up) and opens a `device_flapping` incident → WhatsApp. Availability
    # incidents are KEPT in DB after resolution (the downtime journal needs
    # them), so the count is reconstructed straight from the incidents table.
    flap_threshold_24h: int = 3
    flap_window_hours: int = 24
    flap_check_interval_minutes: int = 10

    # Network-wide high latency — network_latency_aggregate_job computes the
    # share of UP client LRs whose latest lr_latency_ms is at or above
    # lr_latency_critical_ms (100 ms). CONTRÔLE QUOTIDIEN (1440 min) : si la part
    # dépasse network_high_latency_pct (20 %) et que l'échantillon vaut au moins
    # network_latency_min_sample LRs, il envoie un message WhatsApp. Signal
    # réseau-wide (pas un incident par device) → envoi direct. Pas de flag /
    # rétabli : rapport quotidien, n'envoie que si la condition est remplie.
    network_high_latency_pct: int = 20
    network_latency_min_sample: int = 10
    network_latency_check_interval_minutes: int = 1440  # 24 h

    # Daily saturated-Rockets PDF report — rocket_saturation_report_job builds a
    # PDF listing every base-station Rocket whose installed clients reached its
    # capacity ceiling (current >= max)
    # and sends it to the WhatsApp group as a document. Unlike the latency job
    # this is sent EVERY day (even when the list is empty) as a control report.
    # Fires once at scheduler boot (deploy) then daily at this hour, UTC
    # (Mauritania is GMT/UTC+0 → 07:00 local).
    rocket_saturation_report_enabled: bool = True
    rocket_saturation_report_hour: int = 7

    # Per-site infra-equipment budget — each site may hold at most SITE_INFRA_MAX
    # infra devices (Rockets + AF60 + PTP LiteBeam; switches, UISP Power and
    # client LRs are NOT counted). site_infra_report_job sends a daily PDF listing
    # every site with its count and the remaining (+N) / over-budget (-N) margin,
    # and the same roll-up is surfaced on the /capacity page. Like the saturation
    # report it fires once at scheduler boot then daily at the hour, UTC.
    site_infra_max: int = 14
    site_infra_report_enabled: bool = True
    site_infra_report_hour: int = 7

    # ── NetFlow traffic collector ────────────────────────────────────────────
    # Top public destinations our clients consult, grouped by operator/CDN (ASN).
    # The edge router (MikroTik) already exports NetFlow; we point it at this
    # server and a dedicated long-running collector process (RUN_MODE=collector,
    # app/tasks/collector_runner.py) listens on UDP, decodes the flows, resolves
    # each destination IP to its ASN (MaxMind GeoLite2-ASN) and periodically
    # flushes per-(time-bucket, ASN) byte aggregates into ``traffic_dest_stats``.
    # The /traffic page reads them back. This is NOT an APScheduler job (a UDP
    # listener is permanent, not interval-based) — hence its own container.
    netflow_collector_enabled: bool = False
    # Bind host INSIDE the container (0.0.0.0 is fine here — Docker only
    # publishes the port on the LAN IP via docker-compose.lan.yml, never on the
    # public interface; restrict the source to the router at the firewall).
    netflow_listen_host: str = "0.0.0.0"
    netflow_listen_port: int = 2055
    # How often the in-memory aggregate is written to the DB, and the size of
    # each time bucket flows are folded into. Kept at 1 min so the /traffic
    # "débit" view (bytes ÷ bucket seconds → Gb/s) reflects near-current
    # throughput rather than a 5-min average. ASN cardinality is small, so
    # 1-min rows stay cheap.
    netflow_flush_interval_seconds: int = 60
    netflow_bucket_minutes: int = 1
    # Prefixes treated as INTERNAL (our side). A flow's INTERNAL end is the
    # client; its other end is the Internet operator we attribute it to. Must
    # include RFC1918/CGNAT **and our own public WAN prefix**, otherwise post-NAT
    # download flows (operator → our public IP) look operator↔operator and are
    # dropped. Set the WAN prefix per deployment via NETFLOW_INTERNAL_PREFIXES.
    netflow_internal_prefixes: str = "10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,100.64.0.0/10"
    # ASN resolution sources (IP → operator/CDN). Primary: iptoasn.com BGP-derived
    # TSVs (far more complete than GeoLite2 for the long tail — small/regional
    # networks, freshly announced prefixes). Fallback: MaxMind GeoLite2-ASN mmdb.
    # All mounted via the ./backend:/app bind. Refresh the iptoasn files
    # periodically (rebuilt daily). See backend/data/README.md.
    iptoasn_v4_path: str = "/app/data/ip2asn-v4.tsv.gz"
    iptoasn_v6_path: str = "/app/data/ip2asn-v6.tsv.gz"
    geoip_asn_db_path: str = "/app/data/GeoLite2-ASN.mmdb"
    # Retention of the aggregate rows (batched purge, like device_metrics).
    traffic_stats_retention_days: int = 90
    traffic_stats_retention_interval_minutes: int = 360  # every 6 h

    # History behind the device-modal charts (lr_metric_samples): latency, link
    # capacity, link rates. Rows are 5-min buckets written by
    # persist_device_metrics for the metrics in
    # lr_metric_history_service.GRAPH_METRICS — so the cost scales with the
    # NUMBER OF METRICS: ~800 LRs × 288 buckets/day × N metrics. Purged in
    # batches by lr_latency_retention_job.
    # Largeur d'un bucket de l'historique des courbes, en secondes. 60 = un point
    # par relevé de poll (résolution maximale permise par les données). 300 (5 min)
    # divise le volume par ~3 si la table devient trop lourde. Changer la valeur ne
    # réécrit PAS les lignes déjà stockées — elles gardent leur largeur d'origine.
    lr_metric_history_bucket_seconds: int = 60
    lr_metric_history_retention_days: int = 30
    lr_metric_history_retention_interval_minutes: int = 360  # every 6 h

    # Plan d'adressage de MANAGEMENT — les seules IP qu'un équipement a le droit
    # de se voir attribuer par la découverte. Un CPE annonce aussi ses adresses
    # LAN (`192.168.10.1`, `192.168.1.20`, `172.16.0.1` = valeurs d'usine airOS)
    # ou pas d'adresse du tout (`0.0.0.0`, APIPA `169.254.x`). Ces adresses sont
    # PARTAGÉES par des dizaines de CPE : écrites dans `devices.ip_address`, qui
    # est UNIQUE, chacune VOLE la ligne du détenteur précédent (cf.
    # `discovery_service._release_ip_if_held`, qui remet sa victime à
    # `status="unknown"`) — un client sain devient injoignable à cause d'un
    # autre, à l'autre bout du réseau. D'où l'allowlist. Vide = filtre désactivé.
    management_ip_cidrs: str = "10.135.0.0/16"

    # « Hors supervision » : un LR SANS IP (donc hors du sweep de ping — plus
    # rien ne peut mesurer son état) que le contrôleur UISP ne voit pas non plus
    # depuis ce délai. Ni une panne ni un client actif : un abonné dont plus
    # aucune source ne dit quoi que ce soit. Affiché comme tel et exclu du
    # décompte des accès actifs, jamais supprimé — la découverte le récupère
    # seule dès qu'un AP le rapporte avec une IP du plan de management.
    # 60 j (≈ 2 mois) depuis le 2026-09-22, décision opérateur : à 7 j, une
    # antenne éteinte une semaine (client en voyage, coupure prolongée)
    # sortait déjà des accès actifs, alors qu'elle revient d'elle-même.
    out_of_supervision_days: int = 60

    # Fenêtre de confiance de l'IP annoncée par UISP pour une station qu'il ne
    # voit PAS en ligne à l'instant. UISP donne alors la dernière adresse
    # connue : elle vaut ce que vaut sa fraîcheur. Vue il y a 1 h, le bail DHCP
    # n'a quasi sûrement pas bougé ; vue il y a 3 semaines, elle a pu être
    # redonnée à un autre abonné (UISP a réellement rendu la même adresse pour
    # trois abonnés différents). Au-delà de ce délai l'IP est ignorée.
    uisp_ip_trust_hours: int = 24

    # Nettoyage périodique des IP que plus aucune source ne confirme
    # (`ip_hygiene_service`). C'est un FILET : la protection réelle contre une
    # action sur le mauvais abonné est le contrôle d'identité MAC fait avant
    # chaque blocage (`ssh_service.identity_refusal`). Ici on nettoie
    # l'affichage et on réduit la fenêtre.
    ip_cleanup_enabled: bool = True
    ip_cleanup_interval_hours: int = 12
    # Le radio confirme une IP s'il a revu la station depuis moins de N heures.
    ip_cleanup_radio_hours: int = 24

    @property
    def management_ip_cidr_list(self) -> list[str]:
        return [p.strip() for p in self.management_ip_cidrs.split(",") if p.strip()]

    @property
    def netflow_internal_prefix_list(self) -> list[str]:
        return [p.strip() for p in self.netflow_internal_prefixes.split(",") if p.strip()]

    @computed_field(repr=False)
    @property
    def database_url(self) -> str:
        """Async database URL built from individual postgres_* fields.

        repr=False prevents the password from appearing in __repr__ / log dumps.
        """
        return (
            f"postgresql+asyncpg://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @model_validator(mode="after")
    def _validate_production_secrets(self) -> "Settings":
        """In production, refuse to boot with empty API key or default credentials.

        Failing fast at startup is the only way to prevent a silent open API or
        polling jobs that loop on auth failures.
        """
        if self.app_env != "production":
            if not self.api_key:
                logger.warning(
                    "API authentication is DISABLED (api_key is empty) — dev mode only.",
                )
            return self

        errors: list[str] = []
        if not self.api_key:
            errors.append("API_KEY must be set (and non-empty) when APP_ENV=production")
        if self.postgres_password in ("", "supervisor_dev_password"):
            errors.append("POSTGRES_PASSWORD must be set to a strong value in production")

        # Chaque clé cloisonnée doit être une valeur PROPRE. Deux variables
        # portant la même chaîne annulent le cloisonnement sans rien casser de
        # visible : le tiers qui détient l'une détient l'autre, et les tests
        # d'isolation passent toujours (ils comparent des comparateurs, pas des
        # valeurs de déploiement). Le seul endroit où l'erreur peut être
        # attrapée est donc ici, au démarrage.
        scoped = {
            "API_KEY": self.api_key,
            "FAI_API_KEY": self.fai_api_key,
            "LR_VERIFY_API_KEY": self.lr_verify_api_key,
            "UISP_ASSIGN_API_KEY": self.uisp_assign_api_key,
            "CONTENT_BLOCK_API_KEY": self.content_block_api_key,
            "CLIENT_SIGNAL_API_KEY": self.client_signal_api_key,
            "SITE_STATUS_API_KEY": self.site_status_api_key,
            "TICKETING_API_KEY": self.ticketing_api_key,
        }
        seen: dict[str, str] = {}
        for name, value in scoped.items():
            if not value:
                continue  # clé non distribuée — absente, pas dupliquée
            if value in seen:
                errors.append(
                    f"{name} must differ from {seen[value]} — sharing one value between "
                    "two keys defeats the scoping: whoever holds one holds both",
                )
            else:
                seen[value] = name

        if errors:
            raise ValueError(
                "Refusing to start in production with insecure configuration:\n  - "
                + "\n  - ".join(errors),
            )
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Cached settings instance (singleton)."""
    return Settings()
