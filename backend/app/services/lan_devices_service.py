"""Appareils branchés derrière un CPE abonné : MAC, IP, fabricant, nom.

Le CPE fonctionne en **mode routeur** : le routeur de cœur ne voit que la MAC du
CPE, jamais ce qui est derrière. La seule source est donc le CPE lui-même, lu en
SSH (table ARP + baux DHCP) à l'ouverture de la fiche.

⚠️ « Modèle » : aucune source ne donne le modèle exact d'un appareil client. On
rend ce qui est réellement connu — le **fabricant** (préfixe MAC, registre IEEE
embarqué dans ``data/oui_vendors.json.gz``, rien n'est téléchargé à l'appel) et le
**nom** que l'appareil annonce en DHCP. Une MAC « aléatoire » (bit local-admin, ce
que font les téléphones récents) n'a pas de fabricant : on le dit au lieu
d'inventer.
"""

import asyncio
import gzip
import json
import logging
import re
import time
from functools import lru_cache
from pathlib import Path

from app.core.config import get_settings
from app.services import ssh_service

logger = logging.getLogger(__name__)

_OUI_PATH = Path(__file__).resolve().parents[2] / "data" / "oui_vendors.json.gz"
_MAC_RE = re.compile(r"^[0-9a-f]{2}(:[0-9a-f]{2}){5}$")

# Plafond de sessions SSH simultanées pour cette lecture : la file SSH est
# partagée avec les sondes de supervision, une fiche ouverte ne doit pas la saturer.
_SSH_SLOTS = asyncio.Semaphore(4)
# Rouvrir la fiche (ou changer d'onglet) ne doit pas rouvrir une session SSH.
_CACHE_TTL_S = 30.0
_cache: dict[int, tuple[float, dict]] = {}


@lru_cache(maxsize=1)
def _oui_table() -> dict[str, str]:
    try:
        with gzip.open(_OUI_PATH, "rt", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception as exc:  # fichier absent : on dégrade, on ne casse pas la fiche
        logger.warning("Base OUI illisible (%s) — fabricants indisponibles: %s", _OUI_PATH, exc)
        return {}


def normalize_mac(mac: str) -> str:
    return (mac or "").strip().lower()


def is_random_mac(mac: str) -> bool:
    """Bit « administré localement » du 1er octet : MAC générée, pas gravée."""
    try:
        return bool(int(mac.split(":")[0], 16) & 0x02)
    except (ValueError, IndexError):
        return False


def vendor_for(mac: str) -> str | None:
    if is_random_mac(mac):
        return None
    return _oui_table().get(mac.replace(":", "")[:6].upper())


def parse_leases(text: str) -> dict[str, str]:
    """``<expiration> <mac> <ip> <nom> *`` → {mac: nom}. Nom ``*`` = aucun."""
    best: dict[str, tuple[int, str]] = {}
    for line in (text or "").splitlines():
        parts = line.split()
        if len(parts) < 4:
            continue
        mac = normalize_mac(parts[1])
        name = parts[3]
        if not _MAC_RE.match(mac) or name == "*":
            continue
        try:
            expiry = int(parts[0])
        except ValueError:
            expiry = 0
        if mac not in best or expiry >= best[mac][0]:
            best[mac] = (expiry, name)
    return {mac: name for mac, (_e, name) in best.items()}


def parse_lan_devices(arp_text: str, leases_text: str) -> list[dict]:
    """ARP (`ip mac interface`) croisé avec les baux. Trié par IP."""
    names = parse_leases(leases_text)
    devices: dict[str, dict] = {}
    for line in (arp_text or "").splitlines():
        parts = line.split()
        if len(parts) < 2:
            continue
        ip, mac = parts[0], normalize_mac(parts[1])
        if not _MAC_RE.match(mac) or mac == "00:00:00:00:00:00":
            continue
        devices[mac] = {
            "ip": ip,
            "mac": mac.upper(),
            "vendor": vendor_for(mac),
            "random_mac": is_random_mac(mac),
            "hostname": names.get(mac),
        }

    def _ip_key(d: dict) -> tuple:
        return tuple(int(p) if p.isdigit() else 0 for p in d["ip"].split("."))

    return sorted(devices.values(), key=_ip_key)


async def get_lan_devices(device) -> dict:
    """Lecture live des appareils d'un LR. Ne lève pas : ``ok``/``message``."""
    if getattr(device, "device_type", None) != "lr":
        return {"ok": False, "message": "Réservé aux CPE abonnés.", "devices": []}
    if not device.ip_address or device.status != "up":
        return {"ok": False, "message": "CPE hors ligne — lecture impossible.", "devices": []}
    if getattr(device, "topology_mode", None) == "bridge":
        return {
            "ok": False,
            "message": "CPE en mode bridge : la liste de son LAN n'est pas fiable.",
            "devices": [],
        }
    if not device.ssh_username or not device.ssh_password:
        return {"ok": False, "message": "Identifiants SSH manquants sur ce CPE.", "devices": []}

    hit = _cache.get(device.id)
    if hit and time.monotonic() - hit[0] < _CACHE_TTL_S:
        return hit[1]

    async with _SSH_SLOTS:
        ok, message, arp, leases = await ssh_service.read_lan_devices(
            device.ip_address,
            device.ssh_port or 22,
            device.ssh_username,
            device.ssh_password,
            expected_fingerprint=device.ssh_host_fingerprint,
            fallback_passwords=get_settings().lr_fallback_password_list,
            expected_mac=device.mac_address,
        )
    if not ok:
        return {"ok": False, "message": f"Lecture SSH impossible : {message}", "devices": []}
    result = {"ok": True, "message": "OK", "devices": parse_lan_devices(arp, leases)}
    _cache[device.id] = (time.monotonic(), result)
    return result
