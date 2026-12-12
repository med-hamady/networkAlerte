"""Message WhatsApp à TOUS les clients bloqués, par vagues (100, puis 3 h de pause…).

Le script ne fait que METTRE L'ENVOI EN FILE, dans le même mécanisme que la
page /broadcast : c'est le `client_broadcast_job` (conteneur `scheduler`) qui
écrit aux clients, un message toutes les `CLIENT_BROADCAST_DELAY_SECONDS`
(4 s), et qui respecte les vagues. Conséquences voulues :

  - l'envoi survit à un `dc restart`, à une déconnexion SSH, à un reboot :
    rien ne tourne dans le terminal qui l'a lancé ;
  - la progression se suit sur la page **/broadcast** (envoyés / échecs / en
    attente, prochaine vague, temps restant) ou avec `--status` ;
  - « Arrêter l'envoi » sur la page l'arrête au message suivant.

Destinataires = la catégorie « Bloqués » de /access (`client_blocked`), même
règle que la page. Le numéro est lu dans le NOM du LR ; un client sans numéro
n'est pas prévenu (listé par le dry-run). Un numéro partagé par plusieurs LR ne
reçoit qu'un message.

Usage (sur le serveur, alias `dc` du CLAUDE.md) :
    # 1. Déposer le message (UTF-8, arabe et emojis acceptés)
    #    dans backend/scripts/message_bloques.txt   (backend est monté dans le conteneur)
    dc exec backend python scripts/broadcast_blocked_batches.py --message-file scripts/message_bloques.txt
        → DRY-RUN : combien de numéros, combien de vagues, durée totale, clients sans numéro
    dc exec backend python scripts/broadcast_blocked_batches.py --message-file scripts/message_bloques.txt --send
        → met l'envoi en file (vagues de 100, 3 h de pause par défaut)
    dc exec backend python scripts/broadcast_blocked_batches.py --status
        → progression de l'envoi en cours (ou du dernier)

Options : --batch-size 100   --pause-hours 3
"""

import argparse
import asyncio
import datetime
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import select  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.db.session import async_session_factory  # noqa: E402
from app.models.client_broadcast import ClientBroadcast  # noqa: E402
from app.services import client_broadcast_service as svc  # noqa: E402

AUDIENCE = ["blocked"]


def _fmt_duration(seconds: float) -> str:
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m = rem // 60
    return f"{h} h {m:02d} min" if h else f"{m} min"


def _fmt_ts(ts: datetime.datetime | None) -> str:
    return ts.strftime("%Y-%m-%d %H:%M UTC") if ts else "—"


async def _status(broadcast_id: int | None) -> int:
    delay = get_settings().client_broadcast_delay_seconds
    async with async_session_factory() as session:
        if broadcast_id is not None:
            b = await session.get(ClientBroadcast, broadcast_id)
        else:
            b = await svc.running_broadcast(session) or (
                await session.execute(
                    select(ClientBroadcast).order_by(ClientBroadcast.id.desc()).limit(1)
                )
            ).scalar_one_or_none()
        if b is None:
            print("Aucun envoi.")
            return 1
        c = (await svc.status_counts(session, [b.id]))[b.id]
        total = sum(c.values())
        sent, failed, pending = c.get("sent", 0), c.get("failed", 0), c.get("pending", 0)
        now = datetime.datetime.now(datetime.UTC)
        print(f"Envoi n° {b.id} — statut {b.status} — créé {_fmt_ts(b.created_at)} par {b.created_by or '?'}")
        print(f"  Catégories : {b.audiences}")
        print(f"  Destinataires {total} · envoyés {sent} · échecs {failed} · en attente {pending}"
              + (f" · arrêtés {c['cancelled']}" if c.get("cancelled") else ""))
        if total:
            print(f"  Avancement : {round((sent + failed) * 100 / total)} %")
        if b.batch_size:
            done_batches = (sent + failed) // b.batch_size
            n_batches = math.ceil(total / b.batch_size)
            print(f"  Vagues de {b.batch_size}, pause {_fmt_duration(b.batch_pause_seconds or 0)} — "
                  f"{done_batches}/{n_batches} vague(s) terminée(s), "
                  f"{b.batch_progress} message(s) dans la vague en cours")
            if b.status == "running" and b.next_batch_at and b.next_batch_at > now:
                print(f"  ⏸  En pause — prochaine vague à {_fmt_ts(b.next_batch_at)} "
                      f"(dans {_fmt_duration((b.next_batch_at - now).total_seconds())})")
        if b.status == "running":
            print(f"  Fin estimée dans {_fmt_duration(svc.estimate_remaining_seconds(b, pending, delay))}")
            if not svc.service_enabled():
                print("  ⚠️  CLIENT_BROADCAST_ENABLED=false : envoi SUSPENDU tant que le service est arrêté")
        if b.finished_at:
            print(f"  Terminé le {_fmt_ts(b.finished_at)}")
        return 0


async def _create(message: str, batch_size: int, pause_s: int, send: bool) -> int:
    delay = get_settings().client_broadcast_delay_seconds
    async with async_session_factory() as session:
        preview = await svc.select_audience(session, AUDIENCE)
        n = len(preview.recipients)
        n_batches = math.ceil(n / batch_size) if n else 0
        duration = n * delay + max(0, n_batches - 1) * pause_s
        print(f"Clients bloqués : {preview.lr_count} LR")
        print(f"  → {n} numéro(s) distinct(s) recevront le message"
              f" ({preview.duplicate_count} doublon(s) écarté(s))")
        print(f"  → {len(preview.without_phone)} client(s) SANS numéro dans le nom — non prévenus")
        for name in preview.without_phone[:30]:
            print(f"       · {name}")
        if len(preview.without_phone) > 30:
            print(f"       … et {len(preview.without_phone) - 30} autre(s)")
        print(f"  → {n_batches} vague(s) de {batch_size}, {_fmt_duration(pause_s)} de pause entre deux,"
              f" un message toutes les {delay:g} s")
        print(f"  → durée totale estimée : {_fmt_duration(duration)}")
        print("\n----- MESSAGE -----")
        print(message)
        print("-------------------\n")

        if not send:
            print("DRY-RUN : rien n'a été envoyé. Ajouter --send pour mettre l'envoi en file.")
            return 0
        try:
            b = await svc.create_broadcast(
                session, audiences=AUDIENCE, message=message, created_by="script vagues",
                batch_size=batch_size, batch_pause_seconds=pause_s,
            )
        except svc.BroadcastError as exc:
            print(f"REFUSÉ : {exc}")
            return 2
        await session.commit()
        print(f"✅ Envoi n° {b.id} mis en file. La 1re vague part dans la minute.")
        print("   Suivi : page /broadcast, ou --status")
        return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--message-file", type=Path, help="Fichier texte UTF-8 contenant le message")
    ap.add_argument("--batch-size", type=int, default=100)
    ap.add_argument("--pause-hours", type=float, default=3.0)
    ap.add_argument("--send", action="store_true", help="Mettre réellement l'envoi en file")
    ap.add_argument("--status", nargs="?", const=-1, type=int, metavar="ID",
                    help="Afficher la progression (envoi en cours, ou l'envoi ID)")
    args = ap.parse_args()

    if args.status is not None:
        return asyncio.run(_status(None if args.status == -1 else args.status))

    if args.message_file is None:
        ap.error("--message-file est requis (ou --status)")
    message = args.message_file.read_text(encoding="utf-8").strip()
    if not message:
        ap.error("le fichier de message est vide")
    if len(message) > svc.MAX_MESSAGE_LENGTH:
        ap.error(f"message trop long ({len(message)} > {svc.MAX_MESSAGE_LENGTH})")
    if args.batch_size < 1 or args.pause_hours < 0:
        ap.error("--batch-size ≥ 1 et --pause-hours ≥ 0")
    return asyncio.run(_create(message, args.batch_size, int(args.pause_hours * 3600), args.send))


if __name__ == "__main__":
    sys.exit(main())
