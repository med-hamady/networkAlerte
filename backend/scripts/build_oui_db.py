"""Génère `data/oui_vendors.json.gz` (préfixe MAC 24 bits → fabricant) depuis le registre IEEE.

À lancer depuis un poste connecté ; le fichier produit est COMMITÉ (≈ 0,5 Mo) : le
serveur de prod n'a pas d'accès Internet garanti, la fiche équipement ne doit pas
dépendre d'un téléchargement. Rafraîchir de temps en temps (les préfixes s'ajoutent).

    python scripts/build_oui_db.py
"""

import csv
import gzip
import io
import json
import urllib.request
from pathlib import Path

URL = "https://standards-oui.ieee.org/oui/oui.csv"
OUT = Path(__file__).resolve().parent.parent / "data" / "oui_vendors.json.gz"


def main() -> None:
    req = urllib.request.Request(URL, headers={"User-Agent": "network-supervisor-oui-build"})
    raw = urllib.request.urlopen(req, timeout=60).read().decode("utf-8", errors="replace")
    table: dict[str, str] = {}
    for row in csv.DictReader(io.StringIO(raw)):
        prefix = (row.get("Assignment") or "").strip().upper()
        org = " ".join((row.get("Organization Name") or "").split())
        if len(prefix) == 6 and org:
            table[prefix] = org
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(OUT, "wt", encoding="utf-8") as fh:
        json.dump(table, fh, separators=(",", ":"), ensure_ascii=False, sort_keys=True)
    print(f"{len(table)} préfixes → {OUT} ({OUT.stat().st_size // 1024} Ko)")


if __name__ == "__main__":
    main()
