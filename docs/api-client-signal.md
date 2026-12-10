# API — Qualité de connexion d'un abonné par MAC

Renvoie la qualité du **signal radio** et de la **latence Internet** d'un client,
à partir de l'adresse MAC de son équipement (LR).

L'API ne modifie rien : elle mesure et renvoie un verdict.

Destinée à un système tiers qui transmet une MAC et lit le résultat.

> **La latence est mesurée en temps réel** : au moment de l'appel, l'API se
> connecte réellement à l'équipement du client (SSH) et lance un ping vers
> Internet. Elle ne renvoie pas une valeur mise en cache. Trois conséquences :
> - l'appel prend **6 à 15 secondes**, davantage sur un lien radio de mauvaise
>   qualité — c'est-à-dire précisément quand la mesure a le plus de valeur.
>   **Prévoir un timeout client ≥ 60 s** ;
> - un équipement **éteint, injoignable ou sans accès Internet** ressort avec
>   `latency_quality: "indetermine"` et la raison dans `latency_message` — jamais
>   avec une latence de `0` ni une valeur inventée ;
> - le **signal**, lui, est lu de la dernière mesure en base (relevée en continu
>   par la supervision) : c'est instantané, mais daté — voir `measured_at`.

---

## Endpoint

| | |
|---|---|
| **Méthode** | `GET` |
| **URL (accès externe)** | `https://102.215.95.229/api/v1/client-signal` |
| **URL (accès LAN interne)** | `https://10.135.3.25/api/v1/client-signal` |

> **Appeler en `https://`.** Le port 80 répond par une redirection vers HTTPS.
>
> Le certificat est auto-signé : épinglez notre `fullchain.pem` (`--cacert`) ou,
> à défaut, désactivez la vérification (`curl -k`, Postman).
>
> L'accès sur l'IP publique passe par l'allowlist du FortiGate : l'IP source de
> l'appelant doit être autorisée. Cette route n'est **pas** servie sur le
> listener public dédié au système de paiement.

## Authentification

Un en-tête HTTP obligatoire :

```
X-API-Key: <CLE_API_TRANSMISE_SEPAREMENT>
```

- La clé (`CLIENT_SIGNAL_API_KEY`) est communiquée hors de ce document, par
  canal séparé.
- Elle est scellée à cette seule route. Elle n'ouvre **ni** le blocage d'un
  abonné, **ni** le filtre de contenu, **ni** l'inventaire des équipements :
  lire la qualité d'un lien et agir sur l'abonné sont deux pouvoirs distincts.
- Sans en-tête ou clé invalide → `401 Unauthorized`.
- ⚠️ La valeur doit être copiée **sur une seule ligne**, sans espace ni saut de
  ligne (un retour-chariot invisible déclenche « invalid header » côté client).

## Paramètre

| Nom | Emplacement | Obligatoire | Description |
|---|---|---|---|
| `mac` | query string | Oui | Adresse MAC du LR du client. Formats acceptés : `aa:bb:cc:dd:ee:ff`, `aa-bb-cc-dd-ee-ff`, `aabb.ccdd.eeff`, `aabbccddeeff` (casse indifférente). |

Exemple d'appel :

```bash
curl -k --max-time 60 \
  -H "X-API-Key: <CLE>" \
  "https://102.215.95.229/api/v1/client-signal?mac=aa:bb:cc:dd:ee:ff"
```

## Réponse

```json
{
  "mac": "aa:bb:cc:dd:ee:ff",
  "lr_id": 1423,
  "lr_name": "12345 - Ba, Amadou - 22334455",
  "status": "up",
  "signal_dbm": -62.0,
  "quality": "excellent",
  "message": "Signal excellent",
  "measured_at": "2026-09-10T08:41:12Z",
  "latency_avg_ms": 43.2,
  "latency_quality": "excellent",
  "latency_message": "Latence excellente (43 ms)",
  "latency_target": "8.8.8.8",
  "latency_packets_sent": 5,
  "latency_packet_size_bytes": 56,
  "rocket": {
    "id": 312,
    "name": "A2-CT1-EST",
    "mac": "aa:bb:cc:00:11:22",
    "ip_address": "10.135.144.1",
    "site": "A2 CT1",
    "radio_tech": "ltu",
    "status": "up",
    "source": "supervision"
  },
  "site_name": "A2 CT1",
  "site_status": "up",
  "rocket_name": "A2-CT1-EST",
  "rocket_status": "up",
  "lan_devices": {
    "ok": true,
    "message": "OK",
    "devices": [
      {
        "ip": "172.16.0.34",
        "mac": "70:A7:41:17:A6:9D",
        "vendor": "Ubiquiti Inc",
        "random_mac": false,
        "hostname": "36326622MOHAMED"
      }
    ]
  }
}
```

### Appareils branchés sur le LAN du CPE (`lan_devices`)

Champ **ajouté en fin de réponse** : aucun des champs ci-dessus n'a changé.

| Champ | Description |
|---|---|
| `lan_devices.ok` | `true` si la lecture a abouti. `false` sinon — jamais une erreur HTTP, le reste de la réponse n'en dépend pas |
| `lan_devices.message` | `OK`, ou la raison : CPE hors ligne, en mode bridge, identifiants manquants, SSH injoignable, délai dépassé |
| `devices[].ip` | IP de l'appareil sur le LAN du CPE (plage privée 172.16.x, **la même sur beaucoup de CPE** : c'est la MAC qui identifie) |
| `devices[].mac` | MAC de l'appareil |
| `devices[].vendor` | Fabricant déduit du préfixe de la MAC. `null` si la MAC est aléatoire (téléphones récents) — jamais un fabricant inventé |
| `devices[].random_mac` | `true` si la MAC est « aléatoire » (bit local-admin) |
| `devices[].hostname` | Nom annoncé par l'appareil en DHCP, ou `null` |

- Lecture **en direct** par SSH sur le CPE (table ARP + baux DHCP), en lecture
  seule, lancée **en parallèle** de la mesure de latence : elle n'allonge pas
  l'appel. Plafonnée à 25 s.
- `ok: false` avec `devices: []` veut dire **« on n'a pas pu lire »**, pas « aucun
  appareil ». Un CPE lu sans appareil branché renvoie `ok: true` et `devices: []`.
- Un CPE dont l'accès a été coupé pour impayé n'a en général aucun appareil.

### Catégories de signal (`quality`)

Lues de la dernière valeur relevée par la supervision.

| Valeur | Signification |
|---|---|
| `excellent` | ≥ -65 dBm |
| `bien` | -75 à -65 dBm |
| `moyen` | -80 à -75 dBm |
| `faible` | < -80 dBm |
| `indetermine` | Aucune mesure de signal disponible |

### Catégories de latence (`latency_quality`)

Mesurées **en direct** à chaque appel (5 paquets ICMP de 56 octets).

| Valeur | Signification |
|---|---|
| `excellent` | < 80 ms |
| `tres_bien` | 80 à 100 ms |
| `bien` | 100 à 120 ms |
| `mauvaise` | 120 à 150 ms |
| `catastrophique` | ≥ 150 ms |
| `indetermine` | Mesure impossible — la raison est dans `latency_message` |

> ⚠️ **Ne pas confondre `indetermine` avec une mauvaise qualité.** Un équipement
> éteint, sans identifiants ou sans accès Internet donne `indetermine`, pas
> `catastrophique`. Si votre interface affiche un verdict à l'abonné, ces deux
> cas doivent se lire différemment : l'un dit « le lien est mauvais », l'autre
> « nous n'avons pas pu mesurer ».

### Champs bruts

| Champ | Description |
|---|---|
| `lr_id` / `lr_name` | Identifiant interne et nom de l'équipement |
| `status` | Joignabilité du LR vue par la supervision : `up` / `down` / `unknown` |
| `signal_dbm` | Valeur de signal en dBm (`null` si aucune mesure) |
| `measured_at` | Horodatage de la mesure de signal — sa **fraîcheur**. Un signal `excellent` daté de trois jours sur un équipement `down` ne décrit pas l'instant présent. |
| `latency_avg_ms` | Latence moyenne mesurée (`null` si la mesure n'a pas abouti) |
| `latency_target` | Cible pingée depuis l'équipement (ex. `8.8.8.8`) |
| `latency_packets_sent` / `latency_packet_size_bytes` | Paramètres de la mesure |
| `rocket` | Le **Rocket** (point d'accès) auquel l'équipement est connecté — voir ci-dessous. `null` si aucun rattachement n'est connu |

### Rocket de connexion (`rocket`)

Lu en base (pas de mesure live), donc instantané.

| Champ | Description |
|---|---|
| `id` / `name` | Identifiant interne et nom du Rocket |
| `mac` / `ip_address` | MAC et IP de management du Rocket |
| `site` | Site (pylône) du Rocket |
| `radio_tech` | Famille radio : `ltu` ou `airmax` |
| `status` | Joignabilité du Rocket : `up` / `down` / `unknown` |
| `source` | `supervision` = Rocket supervisé, tous les champs renseignés. `uisp` = seul le **nom** de l'AP est connu (annoncé par le contrôleur UISP) ; les autres champs valent `null` |

> Pour un équipement **hors ligne**, `rocket` désigne le dernier point d'accès
> auquel il a été vu connecté.

### État du site et du Rocket (`site_status`, `rocket_status`)

Lus en base, donc instantanés. Ils répondent à la question « la panne vient-elle
de chez nous ? », dans cet ordre : d'abord le site, puis le Rocket.

| Champ | Valeurs | Description |
|---|---|---|
| `site_name` | texte ou `null` | Site auquel le client est raccordé (celui de son Rocket) |
| `site_status` | `up` / `down` / `null` | `down` = le site est en panne (son switch ne répond plus). `null` = le site est inconnu ou n'est pas supervisé |
| `rocket_name` | texte ou `null` | Nom du Rocket du client (même valeur que `rocket.name`). Renseigné **même si le site est en panne** |
| `rocket_status` | `up` / `down` / `unknown` / `null` | État du Rocket du client. **Renseigné uniquement si `site_status` vaut `up`** |

Comment les lire :

| `site_status` | `rocket_status` | Signification |
|---|---|---|
| `down` | `null` | **Panne du site** : tous les clients du site sont touchés |
| `up` | `down` | **Panne du Rocket** : les clients de ce Rocket sont touchés, le reste du site fonctionne |
| `up` | `up` | Le réseau fonctionne jusqu'au Rocket. Un problème viendrait du lien radio ou de l'équipement du client (voir `status`, `quality`, `latency_quality`) |
| `up` | `unknown` | L'état du Rocket n'est pas encore connu |
| `up` | `null` | Le Rocket n'est pas supervisé (`rocket.source` vaut `uisp`) ou n'est pas connu |
| `null` | `null` | Le site n'est pas supervisé : on ne peut pas conclure |

> Quand le site est `down`, `rocket_status` vaut `null` **volontairement** : la
> cause est le site, et l'état du Rocket n'apporte rien. Le champ `rocket.status`
> reste disponible pour qui en a besoin.

Le statut du site suit exactement la même règle que `GET /api/v1/site-status`.

## Codes d'erreur

| Code | Cause | Que faire |
|---|---|---|
| `400` | MAC mal formée | Corriger le format |
| `401` | Clé absente ou invalide | Vérifier l'en-tête `X-API-Key` |
| `404` | Aucun équipement ne porte cette MAC | La MAC n'est pas dans notre inventaire — vérifier auprès de nous |
| `429` | Trop d'appels | Ralentir (plafond : 120 appels/minute) |
| `504` | Timeout du proxy | Ne devrait pas survenir (le proxy attend jusqu'à 120 s) — nous signaler |

## Limites à connaître

- **Débit** : 120 appels par minute et par IP source. Au-delà, `429`.
- **Appel lent** : chaque appel ouvre une session SSH. Pour contrôler un lot de
  clients, **séquencer les appels** plutôt que de les lancer en parallèle : au
  delà d'une dizaine de sessions simultanées, la file d'attente SSH allonge tous
  les temps de réponse, y compris ceux de nos propres sondes de supervision.
- **Pas de mise en cache** côté API : deux appels rapprochés sur la même MAC
  produisent deux mesures réelles. Si vous affichez cette information dans une
  interface rafraîchie automatiquement, mettez en cache **de votre côté**.
- **`/client-signal/history` n'a pas ces contraintes** : pas de SSH, réponse
  rapide. Le plafond de 120 appels/minute est commun aux deux routes.

---

## Courbes sur 7 jours — `GET /api/v1/client-signal/history`

Endpoint **séparé** : les courbes sont lues en base (relevés de la
supervision, les mêmes que sur notre fiche équipement). **Aucune connexion à
l'équipement** : contrairement à `/client-signal`, l'appel répond en moins
d'une seconde. Même clé API, même paramètre `mac`, mêmes codes d'erreur.

```bash
curl -k --max-time 30 \
  -H "X-API-Key: <CLE>" \
  "https://102.215.95.229/api/v1/client-signal/history?mac=aa:bb:cc:dd:ee:ff"
```

```json
{
  "mac": "aa:bb:cc:dd:ee:ff",
  "lr_id": 1423,
  "lr_name": "12345 - Ba, Amadou - 22334455",
  "period": "7d",
  "start": "2026-09-17T08:41:00Z",
  "end": "2026-09-24T08:41:00Z",
  "bin_seconds": 1800,
  "curves": {
    "lr_latency_ms": {
      "label": "Latence Internet", "unit": "ms",
      "threshold": 100.0, "threshold_direction": "max",
      "points": [
        {"t": "2026-09-17T09:00:00Z", "avg": 41.3, "min": 38.0, "max": 57.2}
      ]
    },
    "link_potential_pct": { "label": "Potentiel du lien", "unit": "%", "...": "..." },
    "total_capacity_mbps": { "label": "Capacité du lien", "unit": "Mb/s", "...": "..." },
    "dl_throughput_mbps": { "label": "Débit descendant", "unit": "Mb/s", "...": "..." }
  }
}
```


| Courbe (`curves.<clé>`) | Unité | Seuil d'alerte |
|---|---|---|
| `lr_latency_ms` — latence Internet | ms | anormal **au-dessus** (`threshold_direction: "max"`) |
| `link_potential_pct` — potentiel du lien | % | anormal **en dessous** (`"min"`) — seuil selon la famille radio |
| `total_capacity_mbps` — capacité du lien | Mb/s | anormal **en dessous** (`"min"`) |
| `dl_throughput_mbps` — débit descendant (trafic réel) | Mb/s | aucun (`null`) |

- Un point = une tranche de `bin_seconds` (**30 min**, soit 336 points au plus
  par courbe) : `t` = début de la tranche (UTC), `avg` = moyenne, `min`/`max` =
  extrêmes de la tranche (un pic court reste visible dans `max`).
- ⚠️ **Une tranche sans mesure est ABSENTE, jamais un 0.** Un équipement éteint
  deux jours produit un trou : tracez-le comme tel, ne le reliez pas par une
  droite et ne le remplissez pas de zéros (0 ms se lirait « excellent »).
- Les 4 clés sont **toujours présentes** ; une courbe peut être vide
  (`points: []`), par exemple le potentiel sur un LiteBeam M5, qui ne le
  mesure pas.
- **Capacité ≠ débit** : la capacité est ce que le lien *pourrait* écouler, le
  débit ce qui circule *réellement*. Sur un lien peu utilisé, ils diffèrent
  de plusieurs ordres de grandeur — c'est normal.

